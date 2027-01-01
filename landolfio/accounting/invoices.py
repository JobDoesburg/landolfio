import logging
import re
import time
from decimal import Decimal
from itertools import batched

from django.utils.dateparse import parse_date

from accounting.models import Invoice
from moneybird.administration import Administration

INVOICES_PER_REQUEST = 100
THROTTLE_SECONDS = 5 * 60 + 5
# Moneybird allows 150 requests per 5 minutes, and users need some of them too
PAUSE_SECONDS = 4
TIMEOUT = (5, 60)
NOT_SENT = ("draft", "scheduled")
# Withheld costs are sometimes booked on the account of the deposits too
DEPOSIT = re.compile(r"borg|kaution|deposit", re.IGNORECASE)
# A smaller amount is a correction, rather than a deposit that we still have
MIN_DEPOSIT = Decimal(25)
PATH = "sales_invoices/synchronization"

logger = logging.getLogger(__name__)


def get_deposit_accounts(administration):
    return {
        account["id"]
        for account in administration.get("ledger_accounts", timeout=TIMEOUT)
        if "borg" in account["name"].lower()
    }


def get_deposit(data, accounts):
    """What the customer paid as a deposit, or got back if it is negative."""
    if data["state"] in NOT_SENT:
        return Decimal(0)
    deposit = sum(
        Decimal(line["total_price_excl_tax_with_discount"])
        for line in data["details"]
        if line["ledger_account_id"] in accounts
        and DEPOSIT.search(line["description"] or "")
    )
    if data["state"] == "uncollectible":
        return min(deposit, Decimal(0))
    return Decimal(deposit)


def fetch_invoices(administration, ids):
    try:
        return administration.post(PATH, {"ids": ids}, timeout=TIMEOUT)
    except Administration.Throttled:
        logger.info("Too many requests, waiting for Moneybird")
        time.sleep(THROTTLE_SECONDS)
        return administration.post(PATH, {"ids": ids}, timeout=TIMEOUT)


def update_invoices(administration):
    """
    Fetch the invoices that changed.

    The newest come first. If this stops halfway, a deposit is missing rather than that
    it was returned, so nobody seems to have a deposit that was already returned.
    """
    accounts = get_deposit_accounts(administration)
    if not accounts:
        raise ValueError("There is no ledger account for deposits")
    versions = {
        int(item["id"]): int(item["version"])
        for item in administration.get(
            PATH, params={"filter": "state:all"}, timeout=TIMEOUT
        )
    }
    if not versions:
        raise ValueError("Moneybird gave no invoices")
    known = dict(Invoice.objects.values_list("moneybird_id", "version"))
    changed = sorted(
        (pk for pk in versions if known.get(pk) != versions[pk]), reverse=True
    )
    for index, ids in enumerate(batched(changed, INVOICES_PER_REQUEST)):
        if index:
            time.sleep(PAUSE_SECONDS)
        invoices = fetch_invoices(administration, [str(pk) for pk in ids])
        Invoice.objects.bulk_create(
            [
                Invoice(
                    moneybird_id=int(data["id"]),
                    version=int(data["version"]),
                    contact_moneybird_id=int(data["contact_id"]),
                    date=parse_date(data["invoice_date"] or ""),
                    deposit=get_deposit(data, accounts),
                    unpaid=Decimal(data["total_unpaid"]),
                )
                for data in invoices
            ],
            update_conflicts=True,
            unique_fields=["moneybird_id"],
            update_fields=[
                "version",
                "contact_moneybird_id",
                "date",
                "deposit",
                "unpaid",
            ],
        )
    gone = [pk for pk in known if pk not in versions]
    for ids in batched(gone, 1000):
        Invoice.objects.filter(moneybird_id__in=ids).delete()
    return len(changed)
