from datetime import date

from accounting.models.contact import Contact
from inventory.models.remarks import Remark
from inventory.models.status_change import StatusChange
from inventory_frontend.tests.base import FrontendTestCase


class SearchTest(FrontendTestCase):
    def suggest(self, query):
        return self.client.get(self.url("autocomplete"), {"q": query})

    def get_suggested_names(self, query):
        return [suggestion["name"] for suggestion in self.suggest(query).json()]

    def create_contact(self, first_name, last_name):
        return Contact.objects.create(first_name=first_name, last_name=last_name)

    def hand_out(self, asset, contact, status="issued_rent", day=1):
        StatusChange.objects.create(
            asset=asset,
            new_status=status,
            status_date=date(2026, 12, day),
            contact=contact,
        )

    def test_typed_number_comes_first(self):
        for name in ("22C12", "C12345", "C127", "C123", "C12"):
            self.create_asset(name)
        self.create_asset("C121", status="sold")
        names = ["C12", "C123", "C127", "C12345", "C121", "22C12"]
        for query in ("C12", "c12", "c 12", "C-12"):
            self.assertEqual(self.get_suggested_names(query), names)
            self.assertEqual(self.get_names({"q": query}), names)

    def test_total_is_more_than_the_suggestions(self):
        for i in range(10):
            self.create_asset(f"C{i}")
        response = self.suggest("violin")
        self.assertEqual(len(response.json()), 8)
        self.assertEqual(response.headers["X-Total-Count"], "10")

    def test_customer_name(self):
        customer = self.create_contact("Jan", "de Vries")
        others = [
            self.create_contact("Jan", "Smit"),
            self.create_contact("An", "Vries"),
        ]
        has_now = self.create_asset("V1")
        had_before = self.create_asset("V2")
        mixed = self.create_asset("V3")
        self.hand_out(has_now, customer)
        self.hand_out(had_before, customer)
        self.hand_out(had_before, None, status="available", day=2)
        for day, contact in enumerate(others, start=1):
            self.hand_out(mixed, contact, day=day)
        for query in ("jan vries", "Jan de Vries", "violin jan vries"):
            self.assertEqual(self.get_suggested_names(query)[:2], ["V1", "V2"])

        now, before = self.suggest("jan vries").json()[:2]
        self.assertEqual(now["match"], {"icon": "fa-user", "text": "Jan de Vries"})
        self.assertEqual(before["match"]["text"], "Eerder: Jan de Vries")

    def test_reason_is_only_given_if_you_cannot_see_it(self):
        asset = self.create_asset("V1", size=self.size)
        Remark.objects.create(asset=asset, remark="x" * 80 + " V1 new strings")
        for query in ("V1", "v 1", "violin 4/4"):
            self.assertIsNone(self.suggest(query).json()[0]["match"])
        match = self.suggest("violin strings").json()[0]["match"]
        self.assertEqual(match["icon"], "fa-comment")
        self.assertIn("V1 new strings", match["text"])
        self.assertTrue(match["text"].startswith("…"))

    def test_customers_see_no_names_or_reasons(self):
        contact = self.create_contact("Jan", "de Vries")
        asset = self.create_asset("V1", description="Vries")
        self.hand_out(asset, contact)
        self.hand_out(asset, None, status="available", day=2)
        self.client.post(self.url("customer_mode"))
        self.assertEqual(self.suggest("vries").json(), [])
        self.assertIsNone(self.suggest("V1").json()[0]["match"])


class ContactSearchTest(FrontendTestCase):
    def search(self, query):
        response = self.client.get(self.url("contact_autocomplete"), {"q": query})
        return [contact["name"] for contact in response.json()]

    def test_phone_number(self):
        for name, phone in (
            ("Ann", "06-12345678"),
            ("Ben", "+31 6 12345678"),
            ("Cas", "0031 (0)6 1234 5678"),
            ("Dirk", "024 1234567"),
            ("Eva", None),
        ):
            Contact.objects.create(first_name=name, last_name="Bach", phone=phone)
        mobile = ["Ann Bach", "Ben Bach", "Cas Bach"]
        for query, names in (
            ("06 1234", mobile),
            ("0612345678", mobile),
            ("+31 6 12 34", mobile),
            ("0031612345678", mobile),
            ("345678", mobile),
            ("bach 06-12", mobile),
            ("Ben 06-12345678", ["Ben Bach"]),
            ("+31 24 123", ["Dirk Bach"]),
            ("0699", []),
            ("Eva 0612345678", []),
        ):
            with self.subTest(query=query):
                self.assertCountEqual(self.search(query), names)

    def test_number_in_a_name(self):
        Contact.objects.create(company_name="Studio 2000", moneybird_id=7)
        self.assertEqual(self.search("studio 2000"), ["Studio 2000"])
        response = self.client.get(self.url("contact_autocomplete"), {"q": "studio"})
        self.assertIs(response.json()[0]["on_moneybird"], True)

    def test_only_for_staff(self):
        Contact.objects.create(first_name="Ann", last_name="Bach", phone="0612345678")
        self.client.post(self.url("customer_mode"))
        for _attempt in range(2):
            response = self.client.get(self.url("contact_autocomplete"), {"q": "0612"})
            self.assertEqual(response.status_code, 302)
            self.client.logout()
