from datetime import date
from unittest import mock

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounting.models import Contact
from inventory.models.asset import Asset
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.numbers import find_assets_by_number
from new_rental_customers.models import NewRentalCustomer

MANDATE_URL = "https://moneybird.example/mandate"


class RegistrationTestCase(TestCase):
    def setUp(self):
        self.collection = Collection.objects.create(name="Main", commerce=True)
        self.category = Category.objects.create(name="Cellos", name_singular="cello")
        self.cello = self.create_asset("C12", size=Size.objects.create(name="4/4"))

    def create_asset(self, name, **kwargs):
        return Asset.objects.create(
            name=name,
            category=self.category,
            collection=self.collection,
            local_status="available",
            **kwargs,
        )


class FindAssetsTest(RegistrationTestCase):
    def test_find_assets_by_number(self):
        for name in ("12", "14", "A14", "12A14", "3V7", "BASS-5", "KAM1/2", "PIANO"):
            self.create_asset(name)
        for text, names, unknown in (
            ("", [], []),
            (None, [], []),
            (" , ", [], []),
            ("c12", ["C12"], []),
            ("C 12", ["C12"], []),
            ("Cello C-12.", ["C12"], []),
            ("Cello c12\nStok a14", ["C12", "A14"], []),
            ("12", ["12"], []),
            ("cello 12", ["12"], []),
            ("12 a14", ["12", "A14"], []),
            ("12a14", ["12A14"], []),
            ("3 v 7", ["3V7"], []),
            ("12 14", ["12", "14"], []),
            ("bass 5", ["BASS-5"], []),
            ("bass5, kam 1/2", ["BASS-5", "KAM1/2"], []),
            ("c12 c12", ["C12"], []),
            ("c12 4/4", ["C12"], []),
            ("C12, C13", ["C12"], ["C13"]),
            ("weet ik niet", [], []),
        ):
            with self.subTest(text=text):
                assets, missing = find_assets_by_number(text)
                self.assertEqual([asset.name for asset in assets], names)
                self.assertEqual(missing, unknown)

    def test_check(self):
        url = reverse("new_rental_customers:instrument-check")
        with self.assertNumQueries(2):
            response = self.client.get(url, {"numbers": "c12, x9"})
        self.assertEqual(
            response.json(),
            {
                "found": [{"name": "C12", "description": "cello 4/4"}],
                "unknown": ["x9"],
            },
        )
        self.assertEqual(self.client.get(url).json(), {"found": [], "unknown": []})


class RegistrationFormTestCase(RegistrationTestCase):
    def setUp(self):
        super().setUp()
        for name, target in (
            ("push", "accounting.models.Contact.push_to_moneybird"),
            ("get_url", "accounting.models.Contact.get_payments_mandate_url"),
        ):
            patcher = mock.patch(target)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.get_url.return_value = MANDATE_URL
        self.url = reverse("new_rental_customers:new-rental-customer")
        self.data = {
            "first_name": "John",
            "last_name": "O'Doe",
            "address_1": "Street 1",
            "zip_code": "1234 AB",
            "city": "Nijmegen",
            "country": "NL",
            "phone": "06 12345678",
            "email": "john@example.invalid",
            "instrument_numbers": "c 12",
            "date_received": "2026-12-01",
            "wants_sepa_mandate": "on",
        }

    def register(self, **data):
        return self.client.post(self.url, self.data | data)


class RegistrationTest(RegistrationFormTestCase):
    def test_link_fills_in_the_form(self):
        params = {"instruments": "C12", "date": "2026-12-01"}
        form = self.client.get(self.url, params).context["form"]
        self.assertEqual(form["instrument_numbers"].value(), "C12")
        self.assertIn('value="2026-12-01"', str(form["date_received"]))
        for value in ("", "x", "2026-13-45"):
            form = self.client.get(self.url, {"date": value}).context["form"]
            self.assertEqual(form["date_received"].value(), timezone.localdate())

    def test_register(self):
        response = self.register()
        renter = NewRentalCustomer.objects.get()
        self.assertEqual(renter.assets.get(), self.cello)
        self.assertEqual(renter.date_received, date(2026, 12, 1))
        self.assertTrue(renter.sepa_mandate_sent)
        self.assertEqual(renter.changed_details, {})
        self.assertEqual(Asset.objects.get().current_status, "available")

        self.assertRedirects(response, reverse("new_customers:registered"))
        response = self.client.get(response.url)
        self.assertContains(response, MANDATE_URL)
        self.assertContains(response, "john@example.invalid")

        self.assertEqual(len(mail.outbox), 2)
        message = mail.outbox[1]
        self.assertEqual(message.to, ["john@example.invalid"])
        for body in (message.body, message.alternatives[0].content):
            self.assertIn(MANDATE_URL, body)
            self.assertIn("C12", body)
            self.assertIn("01-12-2026", body)
            self.assertNotIn("Landolfio", body)
        self.assertIn("John O'Doe", message.body)

    def test_without_direct_debit(self):
        response = self.register(wants_sepa_mandate="")
        self.get_url.assert_not_called()
        self.assertNotContains(self.client.get(response.url), MANDATE_URL)
        self.assertNotIn(MANDATE_URL, mail.outbox[1].body)
        self.assertFalse(NewRentalCustomer.objects.get().sepa_mandate_sent)

    def test_problems_with_email_or_moneybird_are_not_shown(self):
        self.get_url.side_effect = Exception
        with mock.patch("new_customers.services.send_email", side_effect=OSError):
            with self.assertLogs(level="ERROR"):
                response = self.register()
        self.assertEqual(NewRentalCustomer.objects.count(), 1)
        response = self.client.get(response.url)
        self.assertNotContains(response, "john@example.invalid")

    def test_known_customer(self):
        contact = Contact.objects.create(
            first_name="john",
            last_name="O'doe",
            email="John@Example.invalid",
            phone="+31612345678",
            address_1="Old street 1",
            address_2="Upstairs",
            zip_code="1234ab",
            city="Nijmegen",
        )
        self.register()
        renter = NewRentalCustomer.objects.get()
        self.assertEqual(renter.contact, contact)
        self.assertEqual(
            renter.changed_details, {"address_1": "Street 1", "address_2": ""}
        )
        contact.refresh_from_db()
        self.assertEqual(contact.address_1, "Old street 1")
        self.assertNotIn("Old street", mail.outbox[1].body)

    def test_same_address_gets_a_limited_number_of_emails(self):
        for number in range(5):
            self.register(first_name=f"John {number}")
        sent = [m for m in mail.outbox if m.to == ["john@example.invalid"]]
        self.assertEqual(len(sent), 3)
        self.assertEqual(NewRentalCustomer.objects.count(), 5)

    def test_same_form_twice_is_registered_once(self):
        for _attempt in range(2):
            response = self.register()
            self.assertContains(self.client.get(response.url), MANDATE_URL)
        self.assertEqual(NewRentalCustomer.objects.count(), 1)
        self.assertEqual(Contact.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 2)

        self.register(instrument_numbers="C13")
        self.assertEqual(NewRentalCustomer.objects.count(), 2)

    def test_mistakes(self):
        response = self.register(
            first_name="www.example.invalid", city="", address_2="www.b", country="X"
        )
        contact = response.context["contact"]
        self.assertEqual(
            set(contact.errors), {"first_name", "city", "address_2", "country"}
        )
        self.assertTrue(contact.has_optional_details)
        self.assertFalse(NewRentalCustomer.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_done_page_without_registration(self):
        response = self.client.get(reverse("new_customers:registered"))
        self.assertRedirects(response, reverse("new_customers:new-customer"))
