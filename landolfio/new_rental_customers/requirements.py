"""What has to be arranged before the ticket of a new renter can be closed."""

from dataclasses import dataclass
from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.formats import number_format
from django.utils.translation import gettext as _

from accounting.invoices import get_deposit, get_deposit_accounts
from inventory.numbers import get_asset_numbers, match_numbers
from inventory.subscriptions import is_not_ended
from moneybird.administration import (
    Administration,
    MoneybirdNotConfiguredError,
    get_moneybird_administration,
)
from moneybird.settings import settings

PAGE_SIZE = 100
# The papers are sometimes made before the customer fills in the form
BEFORE_REGISTRATION = timedelta(days=14)
WITHDRAWN = ("rejected", "archived")

DONE = "done"
CHECK = "check"
MISSING = "missing"
UNKNOWN = "unknown"


@dataclass
class Requirement:
    label: str
    state: str
    text: str
    url: str | None = None


def format_date(day):
    return f"{day:%d-%m-%Y}"


def fetch_documents(administration, kind, contact):
    """All invoices or estimates of a contact."""
    documents, page = [], 1
    while True:
        found = administration.get(
            kind,
            params={
                "filter": f"contact_id:{contact.moneybird_id}",
                "per_page": PAGE_SIZE,
                "page": page,
            },
        )
        documents += found
        if len(found) < PAGE_SIZE:
            return documents
        page += 1


def get_document_url(kind, data):
    administration = settings.MONEYBIRD_ADMINISTRATION_ID
    return f"https://moneybird.com/{administration}/{kind}/{data['id']}"


def get_start(ticket):
    """From when on a document can belong to this registration."""
    created = timezone.localdate(ticket.date_created)
    return min(created, ticket.date_received or created) - BEFORE_REGISTRATION


def check_contract(contact, assets, start, administration, withdrawn=WITHDRAWN):
    """Rental agreements are estimates on Moneybird."""
    label = _("Rental agreement")
    numbers = get_asset_numbers()
    asset_ids = {asset.pk for asset in assets}

    def get_linked(data):
        lines = [line["description"] or "" for line in data["details"]]
        text = "\n".join([data["reference"] or "", *lines])
        return asset_ids.intersection(match_numbers(text, numbers)[0])

    def is_recent(data):
        day = parse_date(data["estimate_date"] or "")
        return day is None or day >= start

    estimates = [
        (get_linked(data), data)
        for data in fetch_documents(administration, "estimates", contact)
        if data["state"] not in withdrawn
    ]
    estimates = [item for item in estimates if item[0] or is_recent(item[1])]
    if not estimates:
        return Requirement(label, MISSING, _("There is no rental agreement yet."))
    linked, data = max(
        estimates,
        key=lambda item: (
            len(item[0]),
            item[1]["sent_at"] or "",
            item[1]["estimate_date"] or "",
        ),
    )
    name = " · ".join(filter(None, [data["estimate_id"], data["reference"]]))
    if data["sent_at"]:
        text = _("%(name)s, sent on %(date)s") % {
            "name": name,
            "date": format_date(parse_date(data["sent_at"][:10])),
        }
    else:
        text = _("%(name)s is not sent yet.") % {"name": name or _("The draft")}
    missing = ", ".join(asset.name for asset in assets if asset.pk not in linked)
    if missing:
        text += "\n" + _("Not on the rental agreement: %(names)s") % {"names": missing}
    state = DONE if data["sent_at"] and not missing else CHECK
    return Requirement(label, state, text, get_document_url("estimates", data))


def describe_subscription(subscription):
    start, end = subscription.start_date, subscription.end_date
    if start and start > timezone.localdate():
        text = _("%(name)s, starts on %(date)s")
    elif start:
        text = _("%(name)s, active since %(date)s")
    else:
        text = "%(name)s"
    text %= {"name": subscription.reference, "date": start and format_date(start)}
    if end:
        text += ", " + _("stops on %(date)s") % {"date": format_date(end)}
    return text


def check_subscription(contact, assets):
    label = _("Subscription")
    subscriptions = list(
        contact.subscriptions.filter(is_not_ended()).prefetch_related("assets")
    )
    if not subscriptions:
        return Requirement(label, MISSING, _("There is no active subscription."))

    asset_ids = {asset.pk for asset in assets}
    rented = {
        subscription: {link.asset_id for link in subscription.assets.all()}
        for subscription in subscriptions
    }
    matching = [item for item in subscriptions if rented[item] & asset_ids]
    texts = [describe_subscription(item) for item in matching or subscriptions]
    url = (matching or subscriptions)[0].moneybird_url

    missing = asset_ids.difference(*rented.values())
    if not asset_ids:
        texts.append(_("No instruments are linked to this ticket, so check this."))
    elif missing:
        names = ", ".join(asset.name for asset in assets if asset.pk in missing)
        texts.append(_("Not on a subscription: %(names)s") % {"names": names})
    state = DONE if asset_ids and not missing else CHECK
    return Requirement(label, state, "\n".join(texts), url)


def check_deposit(ticket, administration):
    label = _("Deposit")
    accounts = get_deposit_accounts(administration)
    invoices = fetch_documents(administration, "sales_invoices", ticket.contact)
    held = sum(get_deposit(data, accounts) for data in invoices)
    charged = [data for data in invoices if get_deposit(data, accounts) > 0]

    if held <= 0 or not charged:
        for data in invoices:
            is_waiting = data["state"] in ("draft", "scheduled")
            if is_waiting and get_deposit({**data, "state": "open"}, accounts) > 0:
                text = _("The invoice with the deposit is not sent yet.")
                url = get_document_url("sales_invoices", data)
                return Requirement(label, CHECK, text, url)
        return Requirement(label, MISSING, _("No deposit has been invoiced."))

    data = max(charged, key=lambda item: item["invoice_date"])
    day = parse_date(data["invoice_date"])
    details = {
        "amount": number_format(held, 2),
        "number": data["invoice_id"],
        "date": format_date(day),
    }
    if day >= get_start(ticket):
        text = _("€ %(amount)s, invoiced on %(date)s (%(number)s)") % details
    else:
        text = _("There already was € %(amount)s, from %(date)s (%(number)s)") % details
    paid = _("not paid yet") if float(data["total_unpaid"]) > 0 else _("paid")
    return Requirement(
        label, DONE, f"{text}, {paid}", get_document_url("sales_invoices", data)
    )


def look_up(label, check, *args, **kwargs):
    """One that cannot be looked up on Moneybird does not hide the others."""
    try:
        return check(*args, get_moneybird_administration(), **kwargs)
    except Administration.Unauthorized:
        text = _("Landolfio has no access to this on Moneybird.")
    except (Administration.Error, MoneybirdNotConfiguredError):
        text = _("Moneybird could not be reached.")
    return Requirement(label, UNKNOWN, text)


def look_up_contract(contact, assets, start, **kwargs):
    label = _("Rental agreement")
    return look_up(label, check_contract, contact, assets, start, **kwargs)


def get_requirements(ticket):
    assets = list(ticket.assets.order_by("name"))
    return [
        look_up_contract(ticket.contact, assets, get_start(ticket)),
        check_subscription(ticket.contact, assets),
        look_up(_("Deposit"), check_deposit, ticket),
    ]
