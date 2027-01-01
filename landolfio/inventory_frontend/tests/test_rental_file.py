from datetime import date, timedelta
from unittest import mock

from django.utils import timezone

from accounting.models import Contact, Invoice, Subscription
from inventory.models.asset import Asset
from inventory.subscriptions import link_subscriptions
from inventory_frontend.queries import with_holder
from inventory_frontend.rental_file import get_rental
from inventory_frontend.tests.base import FrontendTestCase
from mcp_server.tools import call_tool
from moneybird.administration import Administration
from new_rental_customers.models import NewRentalCustomer


class RentalFileTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.clara = self.create_contact("Clara")
        self.robert = self.create_contact("Robert")
        self.violin = self.create_asset("V1")
        self.bow = self.create_asset("S2")
        self.estimates = []
        self.invoices = []
        self.administration = mock.Mock()
        self.administration.get.side_effect = lambda kind, **kwargs: (
            self.estimates if kind == "estimates" else self.invoices
        )
        patcher = mock.patch(
            "new_rental_customers.requirements.get_moneybird_administration",
            return_value=self.administration,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def create_contact(self, name):
        pk = Contact.objects.count() + 1
        return Contact.objects.create(
            first_name=name, last_name="Schumann", moneybird_id=pk
        )

    def change(self, asset, status, day, contact=None):
        change = asset.create_status_change(status, day)
        change.contact = contact
        change.save()

    def rent_out(self, *assets, contact=None, day=date(2026, 2, 20)):
        for asset in assets:
            self.change(asset, "issued_rent", day, contact)

    def take_back(self, *assets, day=date(2026, 5, 1)):
        for asset in assets:
            self.change(asset, "available", day)

    def subscribe(self, reference, contact=None, start=date(2026, 3, 20), **kwargs):
        subscription = Subscription.objects.create(
            reference=reference,
            contact=contact or self.clara,
            start_date=start,
            moneybird_id=Subscription.objects.count() + 1,
            **kwargs,
        )
        link_subscriptions()
        return subscription

    def add_deposit(self, amount, contact=None, day=date(2026, 2, 20), unpaid=0):
        Invoice.objects.create(
            moneybird_id=Invoice.objects.count() + 1,
            version=1,
            contact_moneybird_id=(contact or self.clara).moneybird_id,
            date=day,
            deposit=amount,
            unpaid=unpaid,
        )

    def add_open_invoice(self, unpaid, due_date, state="open"):
        pk = len(self.invoices) + 1
        self.invoices.append(
            {"id": pk, "total_unpaid": unpaid, "due_date": due_date, "state": state}
        )

    def get_item(self, label):
        items = self.get_rental().get_requirements()
        return next((item for item in items if item.label == label), None)

    def add_estimate(self, state="accepted", accepted_at=None):
        self.estimates.append(
            {
                "id": "1",
                "estimate_id": "2026-1",
                "reference": "",
                "state": state,
                "estimate_date": "2026-02-20",
                "sent_at": "2026-02-20",
                "accepted_at": accepted_at,
                "details": [{"description": "V1: viool"}],
            }
        )

    def get_rental(self, asset=None):
        pk = (asset or self.violin).pk
        return get_rental(with_holder(Asset.objects.all()).get(pk=pk))

    def get_states(self, asset=None):
        return [item.state for item in self.get_rental(asset).get_requirements()]

    def test_everything_is_arranged(self):
        self.rent_out(self.violin, self.bow, contact=self.clara)
        self.subscribe("V1, S2")
        self.add_deposit(100)
        self.add_estimate()
        self.assertEqual(self.get_states(), ["done"] * 5)
        self.assertEqual(self.get_rental().check_assets().text, "S2, V1")
        url = self.url("asset_rental", self.violin.pk)
        self.assertContains(self.client.get(self.violin.get_absolute_url()), url)
        response = self.client.get(url)
        self.assertContains(response, "Alles is geregeld.")
        self.assertContains(response, "sinds 20-02-2026")
        self.assertContains(response, f"?holder={self.clara.pk}")

    def test_not_arranged(self):
        self.rent_out(self.violin, contact=self.clara)
        self.assertEqual(
            self.get_states(), ["done", "missing", "missing", "unknown", "done"]
        )
        self.add_deposit(100, self.robert)
        self.assertEqual(self.get_states()[3], "check")

    def test_bow_was_not_rented_out(self):
        self.rent_out(self.violin, contact=self.clara)
        self.subscribe("V1, S2")
        item = self.get_rental().check_assets()
        self.assertEqual(item.state, "check")
        self.assertIn("S2 staat op hetzelfde abonnement", item.text)

    def test_subscription_of_somebody_else(self):
        self.rent_out(self.violin, contact=self.clara)
        self.subscribe("V1")
        self.subscribe("V1", self.robert, date(2026, 1, 1))
        item = self.get_rental().check_subscription()
        self.assertEqual(item.state, "check")
        self.assertIn("Robert Schumann heeft hier ook", item.text)

    def test_unknown_customer(self):
        self.rent_out(self.violin)
        response = self.client.get(self.url("asset_rental", self.violin.pk))
        self.assertContains(response, "niet wie dit huurt")
        self.subscribe("V1")
        self.assertEqual(self.get_rental().contact, self.clara)

    def test_returned(self):
        self.rent_out(self.violin, self.bow, contact=self.clara)
        subscription = self.subscribe("V1, S2")
        self.add_deposit(100)
        self.add_estimate(state="archived")
        self.take_back(self.violin)
        self.change(self.violin, "maintenance_in_house", date(2026, 5, 9))
        rental = self.get_rental()
        self.assertEqual(rental.returned_on, date(2026, 5, 1))
        self.assertIn("S2 is nog bij de klant", rental.check_assets().text)
        self.assertEqual(
            self.get_states(), ["check", "done", "missing", "done", "done"]
        )
        self.take_back(self.bow)
        self.assertEqual(
            self.get_states(), ["done", "done", "missing", "missing", "done"]
        )
        url = self.url("asset_rental", self.violin.pk)
        page = self.violin.get_absolute_url()
        self.assertContains(self.client.get(page), url)
        response = self.client.get(url)
        self.assertContains(response, "Terug van")
        self.assertContains(response, "loopt nog sinds 20-03-2026")
        self.assertContains(response, "geen terugbetaling gevonden")
        subscription.end_date = date(2026, 5, 2)
        subscription.save()
        self.add_deposit(-100, day=date(2026, 5, 2))
        self.assertFalse(self.get_rental().is_relevant)
        self.assertNotContains(self.client.get(page), url)

    def test_subscription_that_is_going_to_stop(self):
        self.rent_out(self.violin, contact=self.clara)
        self.subscribe("V1", end_date=timezone.localdate() + timedelta(days=9))
        self.take_back(self.violin)
        item = self.get_rental().check_subscription()
        self.assertEqual(item.state, "done")
        self.assertIn("stopt op", item.text)

    def test_exchange(self):
        """The customer keeps the bow and the deposit with the next violin."""
        bigger = self.create_asset("V3")
        self.rent_out(self.violin, self.bow, contact=self.clara)
        old = self.subscribe("V1, S2")
        self.add_deposit(100)
        self.take_back(self.violin)
        self.rent_out(bigger, contact=self.clara, day=date(2026, 5, 1))
        self.subscribe("V3, S2", start=date(2026, 5, 20))
        self.assertEqual(self.get_states()[0], "done")
        self.assertEqual(self.get_states()[2:4], ["missing", "done"])
        old.end_date = date(2026, 5, 2)
        old.save()
        self.assertFalse(self.get_rental().is_relevant)

    def test_never_rented_out(self):
        self.assertIsNone(self.get_rental())
        self.subscribe("V1")
        rental = self.get_rental()
        self.assertEqual((rental.contact, rental.returned_on), (self.clara, None))
        self.assertIn("nooit op verhuurd", rental.check_assets().text)
        self.assertTrue(rental.is_relevant)

    def test_later_subscription_of_somebody_else(self):
        self.rent_out(self.violin, contact=self.clara)
        self.take_back(self.violin)
        self.subscribe("V1", self.robert, date(2026, 6, 1))
        rental = self.get_rental()
        self.assertEqual((rental.contact, rental.returned_on), (self.robert, None))

    def test_customer_from_subscription_after_return(self):
        self.rent_out(self.violin)
        self.subscribe("V1", end_date=date(2026, 5, 1))
        self.take_back(self.violin)
        self.assertEqual(self.get_rental().contact, self.clara)

    def test_nothing_for_other_statuses(self):
        for status in ("issued_loan", "issued_unprocessed"):
            self.change(self.violin, status, date(2026, 2, 20), self.clara)
            self.assertIsNone(self.get_rental())
        response = self.client.get(self.url("asset_rental", self.violin.pk))
        self.assertEqual(response.status_code, 404)

    def test_sold_to_the_renter(self):
        self.rent_out(self.violin, contact=self.clara)
        self.subscribe("V1")
        self.change(self.violin, "sold", date(2026, 5, 1), self.clara)
        self.assertIn("heeft de status", self.get_rental().check_assets().text)

    def test_moneybird_is_not_reached(self):
        self.rent_out(self.violin, contact=self.clara)
        self.administration.get.side_effect = Administration.ServerError(500)
        self.assertEqual(self.get_states()[1], "unknown")

    def test_contact_that_is_not_on_moneybird(self):
        self.clara.moneybird_id = None
        self.clara.save()
        self.rent_out(self.violin, contact=self.clara)
        self.assertEqual(self.get_states()[1], "unknown")
        self.administration.get.assert_not_called()

    def test_signed_agreement(self):
        self.rent_out(self.violin, contact=self.clara)
        self.add_estimate(state="late")
        item = self.get_item("Huurcontract")
        self.assertEqual(item.state, "check")
        self.assertIn("nog niet getekend", item.text)
        self.estimates.clear()
        self.add_estimate(accepted_at="2026-02-24")
        item = self.get_item("Huurcontract")
        self.assertEqual(item.state, "done")
        self.assertIn("getekend op 24-02-2026", item.text)

    def test_nobody_has_to_sign_after_the_rental(self):
        self.rent_out(self.violin, contact=self.clara)
        self.take_back(self.violin)
        self.add_estimate(state="late")
        self.assertEqual(self.get_item("Huurcontract").state, "done")

    def test_mandate(self):
        label = "Automatische incasso"
        self.rent_out(self.violin, contact=self.clara)
        self.assertIsNone(self.get_item(label))
        ticket = NewRentalCustomer.objects.create(
            contact=self.clara, wants_sepa_mandate=False
        )
        self.assertIsNone(self.get_item(label))
        ticket.wants_sepa_mandate = True
        ticket.save()
        item = self.get_item(label)
        self.assertEqual((item.state, item.url), ("check", ticket.get_absolute_url()))
        self.clara.moneybird_payments_mandate = True
        self.clara.save()
        self.assertEqual(self.get_item(label).state, "done")
        self.take_back(self.violin)
        self.assertIsNone(self.get_item(label))

    def test_invoices(self):
        self.rent_out(self.violin, contact=self.clara)
        today = timezone.localdate()
        self.add_open_invoice("21.0", str(today))
        item = self.get_item("Facturen")
        self.assertEqual(item.state, "done")
        self.assertIn("nog niet te laat", item.text)
        self.assertEqual(
            self.administration.get.call_args.kwargs["params"]["filter"],
            f"contact_id:{self.clara.moneybird_id},"
            "state:draft|open|pending_payment|late|reminded",
        )
        self.add_open_invoice("21.0", "2026-03-14", "late")
        self.add_open_invoice("20.5", "2026-04-14", "reminded")
        item = self.get_item("Facturen")
        self.assertEqual(item.state, "check")
        self.assertIn("€ 41,50 is niet op tijd betaald", item.text)
        self.assertIn("14-03-2026", item.text)

    def test_deposit_is_not_paid_out(self):
        self.rent_out(self.violin, contact=self.clara)
        self.add_deposit(100)
        self.take_back(self.violin)
        self.add_open_invoice("-100.0", None, "draft")
        self.assertIn("Concept van € -100,00", self.get_item("Facturen").text)
        self.invoices.clear()
        self.add_open_invoice("-100.0", "2026-06-01", "late")
        self.assertIn("nog niet uitbetaald", self.get_item("Facturen").text)
        self.add_deposit(-100, day=date(2026, 5, 2), unpaid=-100)
        item = self.get_rental().check_deposit()
        self.assertEqual(item.state, "check")
        self.assertIn("nog niet uitbetaald", item.text)
        self.assertTrue(self.get_rental().is_relevant)
        Invoice.objects.update(unpaid=0)
        self.assertFalse(self.get_rental().is_relevant)

    def test_assistant(self):
        self.rent_out(self.violin, contact=self.clara)
        text = call_tool("get_asset", {"number": "V1"}, self.user)[0]["text"]
        self.assertIn('"returned_on": null', text)
        self.assertIn("Er is geen actief abonnement", text)
