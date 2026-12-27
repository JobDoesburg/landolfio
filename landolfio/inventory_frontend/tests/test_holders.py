from datetime import date, timedelta

from accounting.models import Subscription
from accounting.models.contact import Contact
from inventory.models.status_change import StatusChange
from inventory_frontend.queries import with_holder
from inventory_frontend.tests.base import FrontendTestCase


class HolderTest(FrontendTestCase):
    """The customer who has an instrument, also if only Moneybird knows who it is."""

    def setUp(self):
        super().setUp()
        self.jan = Contact.objects.create(first_name="Jan", last_name="de Vries")
        self.eva = Contact.objects.create(first_name="Eva", last_name="Smit")
        self.asset = self.create_asset("C123")

    def rent(self, day, contact=None, status="issued_rent"):
        StatusChange.objects.create(
            asset=self.asset, new_status=status, status_date=day, contact=contact
        )

    def subscribe(self, contact, start, end=None, reference="C123, CS45"):
        return Subscription.objects.create(
            contact=contact, reference=reference, start_date=start, end_date=end
        )

    def get_holder(self):
        pk = with_holder(type(self.asset).objects.all()).get(pk=self.asset.pk).holder_id
        return Contact.objects.filter(pk=pk).first()

    def test_newest_subscription_since_it_was_handed_out(self):
        self.rent(date(2026, 9, 1))
        self.assertIsNone(self.get_holder())
        self.subscribe(self.eva, date(2025, 2, 1))
        self.assertIsNone(self.get_holder())
        self.subscribe(self.jan, date(2026, 10, 1))
        self.assertEqual(self.get_holder(), self.jan)

    def test_customer_of_the_status_change_goes_first(self):
        self.rent(date(2026, 9, 1), contact=self.eva)
        self.subscribe(self.jan, date(2026, 10, 1))
        self.assertEqual(self.get_holder(), self.eva)

    def test_ended_subscription(self):
        self.rent(date(2026, 9, 1))
        yesterday = date.today() - timedelta(days=1)
        subscription = self.subscribe(self.jan, date(2026, 10, 1), end=yesterday)
        self.assertIsNone(self.get_holder())
        subscription.end_date = date.today()
        subscription.save()
        self.assertEqual(self.get_holder(), self.jan)

    def test_returned_asset_has_no_holder(self):
        self.rent(date(2026, 9, 1))
        self.subscribe(self.jan, date(2026, 10, 1))
        self.rent(date(2026, 11, 1), status="available")
        self.assertIsNone(self.get_holder())

    def test_pages_show_the_holder(self):
        self.rent(date(2026, 9, 1))
        self.subscribe(self.eva, date(2025, 2, 1))
        self.subscribe(self.jan, date(2026, 10, 1))
        for url in (self.url("list"), self.url("detail", self.asset.pk)):
            self.assertContains(self.client.get(url), "Jan de Vries")
        page = self.client.get(self.url("detail", self.asset.pk))
        self.assertContains(page, "vanaf 01-10-2026")
        self.assertEqual(self.get_names({"holder": self.jan.pk}), ["C123"])
        self.assertEqual(self.get_names({"holder": self.eva.pk}), [])

    def suggest(self, query):
        return self.client.get(self.url("autocomplete"), {"q": query}).json()

    def test_search(self):
        self.rent(date(2026, 9, 1))
        self.subscribe(self.eva, date(2025, 2, 1))
        match = self.suggest("eva smit")[0]["match"]
        self.assertEqual(match["text"], "Abonnement: Eva Smit")
        self.subscribe(self.jan, date(2026, 10, 1))
        self.assertEqual(self.suggest("eva")[0]["match"]["text"], "Eerder: Eva Smit")
        match = self.suggest("jan de vries")[0]["match"]
        self.assertEqual(match, {"icon": "fa-user", "text": "Jan de Vries"})
        self.client.post(self.url("customer_mode"))
        self.assertEqual(self.suggest("jan de vries"), [])


class TintTest(FrontendTestCase):
    def test_sold_and_written_off_assets_have_a_tint(self):
        self.create_asset("V1")
        self.create_asset("V2", status="sold")
        self.create_asset("V3", status="amortized")
        for status, classes in (
            ("available", 'class="asset-card "'),
            ("sold", 'class="asset-card tint tint-sold"'),
            ("amortized", 'class="asset-card tint tint-amortized"'),
        ):
            response = self.client.get(self.url("list"), {"status": status})
            self.assertContains(response, classes, count=1)
            icons = 1 if status == "sold" else 0
            self.assertContains(response, "fa-tag marker-icon is-sold", count=icons)

    def test_suggestions_have_the_same_tint(self):
        self.create_asset("V1")
        self.create_asset("V12", status="sold")
        url = self.url("autocomplete")
        regular, sold = self.client.get(url, {"q": "V1"}).json()
        self.assertEqual((regular["tint"], regular["markers"]), ("", []))
        self.assertEqual(sold["tint"], "tint tint-sold")
        self.assertEqual([marker["label"] for marker in sold["markers"]], ["Verkocht"])
        self.client.post(self.url("customer_mode"))
        suggestions = self.client.get(url, {"q": "V1"}).json()
        self.assertEqual([item["tint"] for item in suggestions], [""])
