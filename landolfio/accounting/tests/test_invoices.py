from datetime import date
from decimal import Decimal
from unittest import mock

from accounting.invoices import PAUSE_SECONDS
from accounting.models import Invoice
from accounting.tasks import sync_invoices
from accounting.tests.test_moneybird import MoneybirdTestCase
from moneybird.administration import Administration


def get_invoice_data(pk, *lines, version=1, state="paid", unpaid="0.0"):
    return {
        "id": str(pk),
        "version": version,
        "contact_id": "7",
        "state": state,
        "invoice_date": None if state == "draft" else "2026-02-20",
        "total_unpaid": unpaid,
        "details": [
            {
                "ledger_account_id": account,
                "description": description,
                "total_price_excl_tax_with_discount": price,
            }
            for account, description, price in lines
        ],
    }


class SyncInvoicesTest(MoneybirdTestCase):
    def setUp(self):
        super().setUp()
        self.invoices = {}
        self.administration.get.side_effect = self.get
        self.administration.post.side_effect = self.post

    def get(self, path, params=None, timeout=None):
        if path == "ledger_accounts":
            return [
                {"id": "1", "name": "Borgen"},
                {"id": "2", "name": "Borgen (voor 2015)"},
                {"id": "3", "name": "Omzet"},
            ]
        return [
            {"id": pk, "version": data["version"]} for pk, data in self.invoices.items()
        ]

    def post(self, path, data, timeout=None):
        return [self.invoices[pk] for pk in data["ids"]]

    def add(self, pk, *lines, **kwargs):
        self.invoices[str(pk)] = get_invoice_data(pk, *lines, **kwargs)

    def get_deposits(self):
        return dict(Invoice.objects.values_list("moneybird_id", "deposit"))

    def test_deposits(self):
        borg = ("1", "Borg", "100.0")
        self.add(1, borg, ("3", "Huur", "20.0"))
        self.add(2, ("2", "Borg (Kaution)", "-100.0"), ("1", "Lakschade", "60.5"))
        self.add(3, borg, state="draft")
        self.add(4, borg, state="uncollectible")
        self.add(5, ("3", "Borgstelling", "10.0"))
        sync_invoices.call()
        self.assertEqual(self.get_deposits(), {1: 100, 2: -100, 3: 0, 4: 0, 5: 0})
        invoice = Invoice.objects.get(moneybird_id=1)
        self.assertEqual(invoice.contact_moneybird_id, 7)
        self.assertEqual(invoice.date, date(2026, 2, 20))

    def test_only_changes_are_fetched(self):
        self.add(1, ("1", "Borg", "100.0"))
        self.add(2)
        sync_invoices.call()
        self.add(1, ("1", "Borg", "50.0"), version=2, unpaid="12.5")
        del self.invoices["2"]
        self.administration.post.reset_mock()
        sync_invoices.call()
        self.administration.post.assert_called_once()
        self.assertEqual(self.administration.post.call_args.args[1], {"ids": ["1"]})
        self.assertEqual(self.get_deposits(), {1: 50})
        self.assertEqual(Invoice.objects.get().unpaid, Decimal("12.5"))

    def test_waits_if_throttled(self):
        self.add(1)
        self.administration.post.side_effect = [
            Administration.Throttled(429),
            [self.invoices["1"]],
        ]
        with mock.patch("accounting.invoices.time.sleep") as sleep:
            sync_invoices.call()
        sleep.assert_called_once()
        self.assertEqual(Invoice.objects.count(), 1)

    def test_newest_invoices_are_kept_if_moneybird_fails(self):
        for pk in range(1, 102):
            self.add(pk)
        self.administration.post.side_effect = [
            self.post(None, {"ids": [str(pk) for pk in range(2, 102)]}),
            Administration.ServerError(500),
        ]
        with (
            mock.patch("accounting.invoices.time.sleep") as sleep,
            self.assertLogs("accounting.tasks", level="ERROR"),
        ):
            sync_invoices.call()
        sleep.assert_called_once_with(PAUSE_SECONDS)
        self.assertEqual(Invoice.objects.count(), 100)
        self.assertFalse(Invoice.objects.filter(moneybird_id=1).exists())

    def test_an_empty_list_deletes_nothing(self):
        self.add(1)
        sync_invoices.call()
        self.invoices = {}
        with self.assertLogs("accounting.tasks", level="ERROR"):
            sync_invoices.call()
        self.assertEqual(Invoice.objects.count(), 1)
