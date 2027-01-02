import json
from datetime import date, timedelta
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.utils.translation import gettext as _

from accounting.models import Contact, Subscription
from inventory.models.asset import Asset
from inventory.subscriptions import link_subscriptions
from inventory_frontend.rentals import find_mobile_number
from inventory_frontend.tests.base import FrontendTestCase
from mcp_server.tools import call_tool
from moneybird.administration import Administration
from new_customers.models import NewCustomer
from new_rental_customers.models import NewRentalCustomer


class RentalTestCase(FrontendTestCase):
    def setUp(self):
        super().setUp()
        push = mock.patch("accounting.models.Contact.push_to_moneybird")
        self.push = push.start()
        self.addCleanup(push.stop)
        self.clara = Contact.objects.create(
            first_name="Clara",
            last_name="Schumann",
            address_1="Old street 1",
            email="clara@example.invalid",
        )
        self.violin = self.create_asset("V1", location=self.shop, location_nr=3)
        self.cello = self.create_asset("C2", category=self.cellos, size=self.size)
        self.today = timezone.localdate()

    def get_status(self, asset):
        return Asset.objects.get(pk=asset.pk).current_status

    def create_renter(self, numbers="V1", assets=(), **kwargs):
        kwargs.setdefault("contact", self.clara)
        kwargs.setdefault("date_received", self.today)
        renter = NewRentalCustomer.objects.create(
            description="", instrument_numbers=numbers, **kwargs
        )
        renter.assets.set(assets)
        return renter


class HandOutTest(RentalTestCase):
    def hand_out(self, **data):
        return self.client.post(
            self.url("hand_out"), {"status_date": self.today.isoformat()} | data
        )

    def test_hand_out(self):
        response = self.client.get(self.url("hand_out"), {"asset": "V1"})
        self.assertEqual(response.context["chosen_assets"], [self.violin])
        response = self.hand_out(
            assets=[self.violin.pk], numbers="c 2", comments="Robert 06-12345678"
        )
        for asset in (self.violin, self.cello):
            self.assertEqual(self.get_status(asset), "issued_unprocessed")
            change = asset.status_changes.last()
            self.assertEqual(change.comments, "Robert 06-12345678")
            self.assertEqual(change.status_date, self.today)
        self.assertIsNone(Asset.objects.get(pk=self.violin.pk).location)

        response = self.client.get(response.url)
        sharing = response.context["sharing"]
        self.assertTrue(
            sharing["url"].endswith(
                f"/customer/rental/new/?instruments=V1,C2&date={self.today}"
            )
        )
        self.assertTrue(sharing["whatsapp"].startswith("https://wa.me/31612345678?"))
        self.assertNotContains(response, "Robert")

    def test_undo_puts_the_instrument_back(self):
        self.hand_out(numbers="v1")
        response = self.client.post(
            self.url("hand_out"), {"action": "undo", "assets": [self.violin.pk]}
        )
        self.assertRedirects(response, self.url("hand_out"))
        violin = Asset.objects.get(pk=self.violin.pk)
        self.assertEqual(violin.current_status, "available")
        self.assertEqual((violin.location, violin.location_nr), (self.shop, 3))
        self.assertEqual(violin.status_changes.count(), 1)
        self.client.post(
            self.url("hand_out"), {"action": "undo", "assets": [self.violin.pk, "x"]}
        )
        self.assertEqual(violin.status_changes.count(), 1)

    def test_undo_is_only_possible_for_a_while(self):
        response = self.client.get(self.hand_out(numbers="v1").url)
        self.assertTrue(response.context["can_undo"])
        self.violin.status_changes.update(created_at=timezone.now() - timedelta(days=1))
        url = self.url("hand_out")
        response = self.client.get(url, {"done": self.violin.pk})
        self.assertFalse(response.context["can_undo"])
        self.client.post(url, {"action": "undo", "assets": [self.violin.pk]})
        self.assertEqual(self.get_status(self.violin), "issued_unprocessed")

    def test_several_instruments_for_one_customer(self):
        bow, other = self.create_asset("B1"), self.create_asset("V9")
        response = self.hand_out(assets=[self.violin.pk, bow.pk], comments="Robert")
        response = self.client.get(response.url)
        self.assertContains(response, "instruments=V1,B1")
        self.hand_out(numbers="v9")

        url = self.url("hand_out")
        earlier = [self.violin.pk, bow.pk]
        response = self.client.get(url, {"with": earlier})
        self.assertEqual(response.context["earlier"], [self.violin, bow])
        self.assertEqual(response.context["earlier_comments"], "Robert")
        response = self.hand_out(**{"with": earlier}, numbers="c2")
        self.assertEqual(
            self.client.get(response.url).context["done"],
            [self.violin, bow, self.cello],
        )

        response = self.client.get(self.url("rentals"))
        self.assertEqual(response.context["handed_out_count"], 4)
        self.assertCountEqual(
            [
                ({asset.name for asset in group["assets"]}, group["note"])
                for group in response.context["handed_out"]
            ],
            [({"V1", "B1", "C2"}, "Robert"), ({"V9"}, "")],
        )
        self.assertContains(response, "instruments=B1,C2,V1&amp;date=")
        self.client.post(url, {"action": "undo", "assets": [*earlier, self.cello.pk]})
        self.assertEqual(self.get_status(self.cello), "available")
        self.assertEqual(self.get_status(other), "issued_unprocessed")

    def test_note(self):
        response = self.hand_out(
            numbers="v1", comments="Robert 06-12345678", note="2 weeks\non trial"
        )
        note = "Robert 06-12345678\n2 weeks\non trial"
        self.assertEqual(self.violin.status_changes.last().comments, note)
        sharing = self.client.get(response.url).context["sharing"]
        self.assertTrue(sharing["whatsapp"].startswith("https://wa.me/31612345678?"))
        self.assertContains(self.client.get(self.url("rentals")), "2 weeks<br>on trial")
        self.create_renter()
        self.assertContains(self.client.get(self.url("rentals")), "2 weeks<br>on trial")

    def test_known_customer(self):
        self.clara.phone, self.clara.moneybird_id = "+31 6 12345678", 5
        self.clara.save()
        customer = {"comments": "Clara Schumann", "contact_id": self.clara.pk}
        response = self.hand_out(numbers="V1", note="on trial", **customer)
        change = self.violin.status_changes.last()
        self.assertEqual((change.contact, change.comments), (self.clara, "on trial"))
        response = self.client.get(response.url)
        sharing = response.context["sharing"]
        self.assertTrue(sharing["whatsapp"].startswith("https://wa.me/31612345678?"))
        self.assertTrue(sharing["mail"].startswith("mailto:clara%40example.invalid?"))
        not_linked = _("Not linked to a customer in Moneybird yet")
        self.assertNotContains(response, not_linked)
        self.assertNotContains(response, "Schumann")

        self.hand_out(**{"with": self.violin.pk}, numbers="C2")
        self.assertEqual(self.cello.status_changes.last().contact, self.clara)
        response = self.client.get(self.url("rentals"))
        self.assertContains(response, "Clara Schumann", count=1)
        self.assertNotContains(response, not_linked)
        response = self.client.get(
            self.url("handed_out"),
            {"asset": self.violin.pk, "choose": "rent"},
            headers={"HX-Request": "true"},
        )
        self.assertContains(response, f'name="contact_id" value="{self.clara.pk}"')
        self.assertContains(response, 'value="Clara Schumann"')

    def test_new_customer(self):
        for contact_id in ("", 999):
            self.hand_out(numbers="V1", comments="Robert", contact_id=contact_id)
            change = self.violin.status_changes.last()
            self.assertEqual((change.contact, change.comments), (None, "Robert"))
        response = self.client.get(self.url("rentals"))
        self.assertContains(response, _("Not linked to a customer in Moneybird yet"))

    def test_correcting_the_customer(self):
        known = {"comments": "Clara", "contact_id": self.clara.pk}
        self.hand_out(numbers="V1", **known)
        self.hand_out(numbers="V1", note="on trial")
        change = self.violin.status_changes.last()
        self.assertEqual((change.contact, change.comments), (self.clara, "on trial"))
        self.hand_out(numbers="V1", comments="Robert")
        change = self.violin.status_changes.last()
        self.assertEqual((change.contact, change.comments), (None, "Robert"))
        self.hand_out(numbers="V1", **known)
        self.assertEqual(self.violin.status_changes.last().contact, self.clara)
        self.assertEqual(self.violin.status_changes.count(), 2)

    def test_choosing_the_customer_later(self):
        self.hand_out(numbers="V1")
        self.hand_out(
            **{"with": self.violin.pk},
            numbers="C2",
            comments="Clara",
            contact_id=self.clara.pk,
        )
        for asset in (self.violin, self.cello):
            self.assertEqual(asset.status_changes.last().contact, self.clara)

    def test_customer_stays_after_a_mistake(self):
        response = self.hand_out(
            numbers="X9", comments="Clara", contact_id=self.clara.pk
        )
        self.assertContains(response, f'name="contact_id" value="{self.clara.pk}"')

    def test_mistakes(self):
        sold = self.create_asset("S3", status="sold")
        for data in (
            {},
            {"numbers": "X9"},
            {"numbers": "V1, X9"},
            {"numbers": "cello"},
            {"assets": [sold.pk]},
            {"numbers": "V1", "status_date": "x"},
            {"assets": ["x"]},
        ):
            with self.subTest(data=data):
                response = self.hand_out(**data)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
        self.assertEqual(self.get_status(self.violin), "available")
        self.assertEqual(self.get_status(sold), "sold")

    def test_handing_out_twice_is_recorded_once(self):
        self.hand_out(numbers="V1")
        self.hand_out(numbers="V1")
        self.assertEqual(self.violin.status_changes.count(), 2)

    def test_adding_a_note_can_be_undone(self):
        self.hand_out(numbers="V1")
        self.hand_out(numbers="V1", comments="Robert")
        self.assertEqual(self.violin.status_changes.count(), 2)
        self.assertEqual(self.violin.status_changes.last().comments, "Robert")
        self.client.post(
            self.url("hand_out"), {"action": "undo", "assets": [self.violin.pk]}
        )
        violin = Asset.objects.get(pk=self.violin.pk)
        self.assertEqual(violin.current_status, "available")
        self.assertEqual((violin.location, violin.location_nr), (self.shop, 3))

    def test_undo_when_it_was_handed_out_before(self):
        self.hand_out(numbers="V1")
        self.violin.status_changes.update(created_at=timezone.now() - timedelta(days=1))
        self.hand_out(numbers="V1", comments="Robert")
        self.assertEqual(self.violin.status_changes.count(), 3)
        response = self.client.post(
            self.url("hand_out"),
            {"action": "undo", "assets": [self.violin.pk]},
            follow=True,
        )
        text = _("Undone. This was already handed out before: %(names)s")
        self.assertEqual(
            [str(message) for message in response.context["messages"]],
            [text % {"names": "V1"}],
        )
        self.assertEqual(self.get_status(self.violin), "issued_unprocessed")

    def test_later_status_stays(self):
        self.violin.create_status_change(
            new_status="under_review", status_date=self.today + timedelta(days=1)
        )
        response = self.hand_out(numbers="V1")
        self.assertRedirects(response, self.url("hand_out"))
        self.assertEqual(self.get_status(self.violin), "under_review")

    def test_card(self):
        for size, copies in (("", 1), ("small", 8)):
            response = self.client.get(self.url("hand_out_card"), {"size": size})
            self.assertEqual(len(response.context["copies"]), copies)
            self.assertContains(response, "/customer/rental/new/")

    def test_only_for_staff(self):
        names = ["hand_out", "hand_out_card", "rentals"]
        self.client.post(self.url("customer_mode"))
        for name in names:
            self.assertRedirects(self.client.get(self.url(name)), self.url("list"))
        self.client.logout()
        for name in names:
            self.assertEqual(self.client.get(self.url(name)).status_code, 302)
        self.hand_out(numbers="V1")
        self.assertEqual(self.get_status(self.violin), "available")

    def test_mobile_numbers(self):
        for text, number in (
            ("Piet 06-12345678", "31612345678"),
            ("+31 6 12 34 56 78", "31612345678"),
            ("0031 (0)6 12345678", "31612345678"),
            ("024 1234567", ""),
            ("061234567890", ""),
            ("Piet", ""),
        ):
            self.assertEqual(find_mobile_number(text), number, text)

    def test_buttons_on_the_instrument_page(self):
        url = self.url("detail", self.violin.pk)
        self.assertContains(self.client.get(url), f"{self.url('hand_out')}?asset=V1")
        self.hand_out(numbers="V1")
        response = self.client.get(url)
        self.assertContains(response, f"{self.url('hand_out')}?done={self.violin.pk}")
        self.assertEqual(response.context["quick_actions"][0]["id"], "rent")


class HandedOutTest(RentalTestCase):
    def setUp(self):
        super().setUp()
        self.assets = [self.violin, self.cello]
        self.client.post(
            self.url("hand_out"),
            {
                "status_date": self.today.isoformat(),
                "numbers": "V1 C2",
                "comments": "Robert",
            },
        )

    def process(self, action, **data):
        data = {"status_date": self.today.isoformat(), "comments": ""} | data
        return self.client.post(
            self.url("handed_out"),
            {"asset": [asset.pk for asset in self.assets], "action": action} | data,
            headers={"HX-Request": "true"},
        )

    def open(self, **data):
        return self.client.get(
            self.url("handed_out"),
            {"asset": [asset.pk for asset in self.assets]} | data,
            headers={"HX-Request": "true"},
        )

    def test_form(self):
        self.assertContains(self.open(choose="loan"), "Robert</textarea>")
        response = self.open(choose="return")
        self.assertContains(response, 'name="location"')
        self.assertNotContains(response, "Robert</textarea>")
        self.assertNotContains(self.open(), "<textarea")
        response = self.client.get(self.url("handed_out"))
        self.assertRedirects(response, self.url("rentals"))

    def test_lent_out(self):
        response = self.process(
            "loan",
            new_status="issued_loan",
            contact_name="Clara",
            contact_id=self.clara.pk,
            comments="Robert",
        )
        self.assertIn("Clara", response.context["group"]["outcome"])
        self.assertEqual(response.context["counts"]["handed-out"], 0)
        for asset in self.assets:
            self.assertEqual(self.get_status(asset), "issued_loan")
            change = asset.status_changes.last()
            self.assertEqual((change.contact, change.comments), (self.clara, "Robert"))
        self.process("loan", new_status="issued_loan")
        self.assertEqual(self.violin.status_changes.count(), 3)

    def test_back_again(self):
        response = self.process(
            "return", new_status="available", location=self.shop.pk, location_nr=3
        )
        self.assertTrue(response.context["group"]["outcome"])
        violin = Asset.objects.get(pk=self.violin.pk)
        self.assertEqual(violin.current_status, "available")
        self.assertEqual((violin.location, violin.location_nr), (self.shop, 3))

    def test_part_of_it_is_back(self):
        response = self.process(
            "return",
            asset=[self.cello.pk],
            group=[self.violin.pk, self.cello.pk],
            new_status="available",
        )
        self.assertTrue(response.context["group"]["outcome"])
        self.assertEqual(response.context["group"]["assets"], [self.violin])
        self.assertEqual(self.get_status(self.cello), "available")
        self.assertEqual(self.get_status(self.violin), "issued_unprocessed")

    def test_mistakes(self):
        yesterday = (self.today - timedelta(days=1)).isoformat()
        for action, data in (
            ("return", {"new_status": "available", "status_date": yesterday}),
            ("loan", {"new_status": "issued_loan", "status_date": "x"}),
            ("loan", {"new_status": "issued_loan", "contact_name": "Nobody"}),
            ("loan", {"asset": [], "group": [self.violin.pk]}),
        ):
            with self.subTest(data=data):
                response = self.process(action, **data)
                self.assertTrue(response.context["error"])
                self.assertContains(response, "<textarea")
        for action, status in (("loan", "sold"), ("return", ""), ("x", "available")):
            response = self.process(action, new_status=status)
            self.assertEqual(response.status_code, 404)
        for asset in self.assets:
            self.assertEqual(self.get_status(asset), "issued_unprocessed")
            self.assertEqual(asset.status_changes.count(), 2)

    def test_only_for_staff(self):
        self.client.post(self.url("customer_mode"))
        self.process("loan", new_status="issued_loan")
        self.client.logout()
        self.process("loan", new_status="issued_loan")
        self.assertEqual(self.get_status(self.violin), "issued_unprocessed")


class NotStoppedTest(RentalTestCase):
    """Something comes back, while the customer still pays for it on Moneybird."""

    def setUp(self):
        super().setUp()
        for asset in (self.violin, self.cello):
            asset.create_status_change("issued_rent", date(2026, 2, 1))

    def subscribe(self, reference, **kwargs):
        kwargs.setdefault("start_date", date(2026, 3, 1))
        Subscription.objects.create(
            reference=reference,
            contact=self.clara,
            moneybird_id=Subscription.objects.count() + 1,
            **kwargs,
        )
        link_subscriptions()

    def take_back(self, status="available"):
        data = {
            "action": "create_status_change",
            "new_status": status,
            "status_date": self.today.isoformat(),
        }
        url = self.url("detail", self.violin.pk)
        response = self.client.post(url, data, follow=True)
        return [
            str(m) for m in response.context["messages"] if m.level_tag != "success"
        ]

    def test_exchange(self):
        self.subscribe("V1")
        self.subscribe("V1 schaderegeling")
        self.subscribe("C2")
        (warning,) = self.take_back("under_review")
        self.assertEqual(warning.count("<li>"), 2)
        self.assertIn("Clara", warning)
        self.assertNotIn("C2", warning)

    def test_starts_later(self):
        self.subscribe("V1", start_date=self.today + timedelta(days=9))
        self.assertEqual(len(self.take_back()), 1)

    def test_already_stopped(self):
        self.subscribe("V1", end_date=self.today + timedelta(days=9))
        self.subscribe("C2")
        self.assertEqual(self.take_back(), [])

    def test_not_taken_back(self):
        self.subscribe("V1")
        self.assertEqual(self.take_back("issued_loan"), [])
        self.assertEqual(self.take_back(""), [])
        self.take_back()
        self.assertEqual(self.take_back("under_review"), [])

    def test_bulk(self):
        self.subscribe("V1, C2")
        data = {
            "action": "status",
            "asset_ids": json.dumps([str(self.violin.pk), str(self.cello.pk)]),
            "new_status": "available",
            "status_date": self.today.isoformat(),
        }
        response = self.client.post(self.url("bulk_update"), data, follow=True)
        self.assertContains(response, "<li>", count=1)

    def test_handed_out(self):
        self.subscribe("V1")
        self.violin.create_status_change("issued_unprocessed", self.today)
        data = {
            "action": "return",
            "asset": self.violin.pk,
            "new_status": "available",
            "status_date": self.today.isoformat(),
        }
        url = self.url("handed_out")
        response = self.client.post(url, data, headers={"HX-Request": "true"})
        self.assertContains(response, "alert-warning")

    def test_registration(self):
        self.subscribe("V1")
        self.violin.status_changes.all().delete()
        renter = self.create_renter()
        data = {
            "action": "return",
            "asset": self.violin.pk,
            "new_status": "available",
            "status_date": self.today.isoformat(),
        }
        url = self.url("rental_process", renter.pk)
        response = self.client.post(url, data, headers={"HX-Request": "true"})
        self.assertContains(response, "alert-warning")

    def test_assistant(self):
        self.subscribe("V1")
        data = {"number": "V1", "status": "available"}
        result = call_tool("change_status", data, self.user)
        self.assertIn("subscriptions_without_end_date", str(result))


class ProcessRentalTest(RentalTestCase):
    def process(self, renter, **data):
        data.setdefault("action", "confirm")
        return self.client.post(
            self.url("rental_process", renter.pk), data, headers={"HX-Request": "true"}
        )

    def test_list(self):
        self.violin.create_status_change(
            new_status="issued_unprocessed", status_date=self.today, comments="Piet"
        )
        self.cello.create_status_change(
            new_status="issued_unprocessed", status_date=self.today
        )
        self.create_renter("c2", assets=[self.cello])
        self.create_renter("zz9")
        self.create_renter(date_due=self.today + timedelta(days=1))
        self.create_renter(closed=True)
        response = self.client.get(self.url("rentals"))
        self.assertEqual(
            [group["assets"] for group in response.context["handed_out"]],
            [[self.violin]],
        )
        self.assertContains(response, "Piet")
        self.assertContains(response, "zz9")
        self.assertEqual(response.context["renter_count"], 2)
        dashboard = self.client.get(self.url("dashboard"))
        self.assertEqual(dashboard.context["renter_count"], 2)
        self.assertEqual(dashboard.context["handed_out_count"], 1)

    def test_confirm(self):
        self.violin.create_status_change(
            new_status="issued_unprocessed", status_date=self.today
        )
        received = self.today - timedelta(days=1)
        renter = self.create_renter("v1, c 2", date_received=received)
        response = self.process(renter)
        self.assertContains(response, "V1")
        renter.refresh_from_db()
        self.assertTrue(renter.closed)
        self.assertCountEqual(renter.assets.all(), [self.violin, self.cello])
        for asset, day in ((self.violin, self.today), (self.cello, received)):
            self.assertEqual(self.get_status(asset), "issued_rent")
            change = asset.status_changes.last()
            self.assertEqual(change.contact, self.clara)
            self.assertEqual(change.status_date, day)
        self.process(renter)
        self.assertEqual(self.cello.status_changes.count(), 2)

    def test_lent_out(self):
        renter = self.create_renter("v1")
        response = self.process(renter, action="loan")
        self.assertIn("Clara", response.context["outcome"])
        self.assertEqual(self.get_status(self.violin), "issued_loan")
        self.assertEqual(self.violin.status_changes.last().contact, self.clara)
        renter = self.create_renter("zz9")
        self.process(renter, action="loan", numbers="c2")
        self.assertEqual(self.get_status(self.cello), "issued_loan")

    def test_back_again(self):
        self.violin.create_status_change(
            new_status="issued_unprocessed", status_date=self.today
        )
        renter = self.create_renter("v1")
        url = self.url("rental_process", renter.pk)
        response = self.client.get(
            url, {"choose": "return"}, headers={"HX-Request": "true"}
        )
        self.assertContains(response, 'name="location"')
        data = {"action": "return", "new_status": "available", "asset": self.violin.pk}
        yesterday = self.today - timedelta(days=1)
        response = self.process(renter, status_date=yesterday.isoformat(), **data)
        self.assertTrue(response.context["error"])
        self.assertContains(response, 'name="location"')
        renter.refresh_from_db()
        self.assertFalse(renter.closed)
        response = self.process(renter, status_date=self.today.isoformat(), **data)
        renter.refresh_from_db()
        self.assertTrue(renter.closed)
        self.assertEqual(self.get_status(self.violin), "available")
        self.assertIn("Clara", self.violin.status_changes.last().comments)

    def test_part_of_it_is_back(self):
        renter = self.create_renter("v1 c2")
        self.process(
            renter,
            action="return",
            new_status="available",
            asset=self.cello.pk,
            status_date=self.today.isoformat(),
        )
        renter.refresh_from_db()
        self.assertFalse(renter.closed)
        self.assertEqual(self.get_status(self.cello), "available")
        response = self.process(renter)
        self.assertEqual(response.context["processed"], [self.violin])
        self.assertEqual(self.get_status(self.cello), "available")
        renter.refresh_from_db()
        self.assertTrue(renter.closed)

    def test_contact_is_added_when_already_rented_out(self):
        self.violin.create_status_change(
            new_status="issued_rent", status_date=self.today
        )
        renter = self.create_renter(date_received=date(2026, 2, 1))
        self.process(renter)
        change = self.violin.status_changes.get(new_status="issued_rent")
        self.assertEqual(change.contact, self.clara)
        self.assertEqual(change.status_date, self.today)

    def test_status_that_changed_later_is_left_alone(self):
        self.violin.status_changes.create(
            new_status="issued_rent", status_date=date(2026, 2, 1), contact=self.clara
        )
        self.violin.create_status_change(
            new_status="available", status_date=date(2026, 6, 1)
        )
        renter = self.create_renter(date_received=date(2026, 2, 1))
        response = self.process(renter)
        self.assertEqual(response.context["ticket"].items[0]["kind"], "changed_later")
        self.assertTrue(response.context["error"])
        renter.refresh_from_db()
        self.assertFalse(renter.closed)
        self.process(renter, action="close")
        renter.refresh_from_db()
        self.assertTrue(renter.closed)
        self.assertEqual(self.get_status(self.violin), "available")

    def test_instrument_of_another_customer(self):
        robert = Contact.objects.create(first_name="Robert", last_name="Schumann")
        first = self.create_renter(contact=robert)
        second = self.create_renter("V1, C2")
        response = self.process(first)
        self.assertEqual(response.context["counts"]["renters"], 1)
        response = self.process(second)
        self.assertEqual(response.context["processed"], [self.cello])
        self.assertEqual(self.violin.status_changes.last().contact, robert)

        third = self.create_renter(date_received=self.today + timedelta(days=30))
        response = self.client.get(self.url("rentals"))
        item = response.context["tickets"][0].items[0]
        self.assertEqual((item["kind"], item["attention"]), ("to_rent", True))
        self.process(third)
        self.assertEqual(self.violin.status_changes.last().contact, self.clara)

    def test_number_that_was_not_recognized(self):
        sold = self.create_asset("S3", status="sold")
        renter = self.create_renter("zz9")
        for numbers in ("", "X9", "cello", sold.name):
            response = self.process(renter, numbers=numbers)
            self.assertTrue(response.context["error"], numbers)
        self.assertEqual(self.get_status(sold), "sold")
        self.process(renter, numbers="v1")
        self.assertEqual(self.get_status(self.violin), "issued_rent")
        self.assertEqual(renter.assets.get(), self.violin)

    def test_changed_details(self):
        changes = {"address_1": "New street 2"}
        renter = self.create_renter(changed_details=changes)
        response = self.client.get(self.url("rentals"))
        self.assertContains(response, "Old street 1")
        self.assertContains(response, "New street 2")
        self.push.side_effect = Administration.InvalidData(422, "No valid address")
        response = self.process(renter, action="accept_details")
        self.assertContains(response, "No valid address")
        self.clara.refresh_from_db()
        self.assertEqual(self.clara.address_1, "Old street 1")
        self.push.side_effect = None
        self.process(renter, action="accept_details")
        self.clara.refresh_from_db()
        self.assertEqual(self.clara.address_1, "New street 2")
        renter.refresh_from_db()
        self.assertEqual(renter.changed_details, {})

        customer = NewCustomer.objects.create(
            contact=self.clara, description="", changed_details={"phone": "1"}
        )
        url = customer.get_absolute_url()
        self.assertContains(self.client.get(url), 'value="reject_details"')
        self.client.post(url, {"action": "reject_details"})
        customer.refresh_from_db()
        self.assertEqual(customer.changed_details, {})
        self.clara.refresh_from_db()
        self.assertIsNone(self.clara.phone)

    def test_moneybird_error_changes_nothing(self):
        renter = self.create_renter()
        self.push.side_effect = Administration.InvalidData(422, "No valid address")
        response = self.process(renter)
        self.assertContains(response, "No valid address")
        renter.refresh_from_db()
        self.assertFalse(renter.closed)
        self.assertEqual(self.get_status(self.violin), "available")

    def test_nothing_is_skipped_while_processing(self):
        renters = [self.create_renter("zz9") for _number in range(45)][::-1]
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url("rentals"))
        self.assertLess(len(queries), 20)
        self.assertEqual(response.context["tickets"], renters[:20])
        for renter in renters[:5]:
            self.process(renter, action="close")
        response = self.client.get(
            self.url("rentals"),
            {"page": 2},
            headers={"HX-Request": "true", "HX-Target": "list-next"},
        )
        self.assertEqual(response.context["tickets"], renters[20:40])

    def test_protection(self):
        renter = self.create_renter()
        self.assertEqual(self.process(renter, action="x").status_code, 404)
        self.client.logout()
        self.assertEqual(self.process(renter).status_code, 302)
        self.assertEqual(self.get_status(self.violin), "available")
