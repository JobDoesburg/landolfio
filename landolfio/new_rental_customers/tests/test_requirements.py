from datetime import date
from unittest import mock

from accounting.models import Contact, Subscription
from accounting.tests.test_invoices import get_invoice_data
from inventory_frontend.tests.base import FrontendTestCase
from moneybird.administration import Administration
from new_rental_customers.models import NewRentalCustomer
from new_rental_customers.requirements import get_requirements

BORG = ("1", "Borg", "100.0")
BORG_BACK = ("1", "Borg", "-100.0")


class RequirementsTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.clara = Contact.objects.create(
            first_name="Clara", last_name="Schumann", moneybird_id=7
        )
        self.violin = self.create_asset("V1")
        self.bow = self.create_asset("S2")
        self.ticket = NewRentalCustomer.objects.create(
            contact=self.clara, description="", date_received=date(2026, 2, 20)
        )
        self.ticket.assets.set([self.violin, self.bow])
        self.documents = {
            "ledger_accounts": [{"id": "1", "name": "Borgen"}],
            "estimates": [],
            "sales_invoices": [],
        }
        administration = mock.Mock()
        administration.get.side_effect = self.get
        patcher = mock.patch(
            "new_rental_customers.requirements.get_moneybird_administration",
            return_value=administration,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path, params=None, timeout=None):
        documents = self.documents[path]
        if isinstance(documents, Exception):
            raise documents
        if params:
            self.assertEqual(params["filter"], "contact_id:7")
            start = (params["page"] - 1) * params["per_page"]
            return documents[start : start + params["per_page"]]
        return documents

    def add_estimate(self, pk, reference, **kwargs):
        self.documents["estimates"].append(
            {
                "id": str(pk),
                "estimate_id": f"2026-{pk}",
                "reference": reference,
                "state": "open",
                "estimate_date": "2026-02-21",
                "sent_at": "2026-02-21",
                "accepted_at": "2026-02-22",
                "details": [],
            }
            | kwargs
        )

    def add_invoice(self, pk, *lines, day="2026-02-20", **kwargs):
        data = get_invoice_data(pk, *lines, **kwargs)
        if data["invoice_date"]:
            data["invoice_date"] = day
        self.documents["sales_invoices"].append(data | {"invoice_id": f"F{pk}"})

    def add_subscription(self, *assets, **kwargs):
        Subscription.objects.create(
            contact=self.clara,
            reference=", ".join(asset.name for asset in assets),
            **{"start_date": date(2026, 3, 20)} | kwargs,
        )

    def check(self, index):
        requirement = get_requirements(self.ticket)[index]
        return requirement.state, requirement.text

    def test_contract(self):
        self.assertEqual(self.check(0)[0], "missing")
        self.add_estimate(1, "C9", estimate_date="2020-01-01", sent_at="2020-01-01")
        self.add_estimate(2, "V1", state="rejected")
        self.assertEqual(self.check(0)[0], "missing")
        self.add_estimate(3, "V1, S2", estimate_id=None, state="draft", sent_at=None)
        self.assertEqual(self.check(0), ("check", "V1, S2 is nog niet verstuurd."))
        self.add_estimate(4, "V1, S2")
        self.assertEqual(
            self.check(0),
            (
                "done",
                "2026-4 · V1, S2, verstuurd op 21-02-2026, getekend op 22-02-2026",
            ),
        )

    def test_contract_for_other_instruments(self):
        self.create_asset("C9")
        self.add_estimate(1, "C9", estimate_date="2020-01-01", sent_at="2020-01-01")
        self.assertEqual(self.check(0)[0], "missing")
        self.add_estimate(2, "C9")
        sent = (
            "verstuurd op 21-02-2026, getekend op 22-02-2026\nNiet op het huurcontract:"
        )
        self.assertEqual(self.check(0), ("check", f"2026-2 · C9, {sent} S2, V1"))
        lines = [{"description": "V11: 4/4 viool"}, {"description": "S2: strijkstok"}]
        self.add_estimate(3, "", details=lines)
        self.assertEqual(self.check(0), ("check", f"2026-3, {sent} V1"))
        lines = [{"description": "V1: 4/4 viool"}, {"description": "S2: strijkstok"}]
        self.add_estimate(4, None, details=lines, sent_at="2026-02-01")
        self.assertEqual(
            self.check(0),
            ("done", "2026-4, verstuurd op 01-02-2026, getekend op 22-02-2026"),
        )

    def test_subscription(self):
        self.add_subscription(
            self.violin,
            self.bow,
            start_date=date(2020, 1, 1),
            end_date=date(2021, 1, 1),
        )
        self.assertEqual(self.check(1)[0], "missing")
        self.add_subscription(self.violin)
        state, text = self.check(1)
        self.assertEqual(state, "check")
        self.assertIn("Niet op een abonnement: S2", text)
        self.add_subscription(self.bow, start_date=date(2099, 1, 2))
        state, text = self.check(1)
        self.assertEqual(state, "done")
        self.assertIn("V1, actief sinds 20-03-2026", text)
        self.assertIn("S2, gaat in op 02-01-2099", text)

    def test_deposit_on_new_invoice(self):
        self.add_invoice(1, BORG, state="draft")
        self.assertEqual(self.check(2)[0], "check")
        self.add_invoice(2, BORG, unpaid="121.0")
        state, text = self.check(2)
        self.assertEqual(state, "done")
        self.assertEqual(
            text, "€ 100,00, gefactureerd op 20-02-2026 (F2), nog niet betaald"
        )

    def test_deposit_of_earlier_rental(self):
        self.add_invoice(1, BORG, day="2020-01-01")
        for pk in range(2, 102):
            self.add_invoice(pk, ("3", "Huur", "20.0"))
        state, text = self.check(2)
        self.assertEqual(state, "done")
        self.assertEqual(text, "Er was al € 100,00, van 01-01-2020 (F1), betaald")
        self.add_invoice(102, BORG_BACK, day="2021-01-01")
        self.assertEqual(self.check(2)[0], "missing")

    def test_panel(self):
        url = self.url("ticket_requirements", self.ticket.pk)
        self.assertContains(self.client.get(self.ticket.get_absolute_url()), url)
        self.add_subscription(self.violin, self.bow)
        self.add_invoice(2, BORG)
        self.add_estimate(1, "V1, S2")
        response = self.client.get(url)
        self.assertContains(response, "dit ticket kan dicht")
        self.assertContains(response, "/estimates/1")
        self.documents["estimates"] = Administration.Unauthorized(401)
        response = self.client.get(url)
        self.assertContains(response, "geen toegang")
        self.assertContains(response, "gefactureerd op")
        self.assertNotContains(response, "dit ticket kan dicht")
        self.documents["estimates"] = Administration.Throttled(429)
        self.assertContains(self.client.get(url), "te veel verzoeken")
        self.ticket.close()
        self.assertNotContains(self.client.get(self.ticket.get_absolute_url()), url)
