from datetime import date
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from accounting.models import Contact, Subscription
from accounting.models.contact import ContactResourceType
from accounting.models.subscription import SubscriptionResourceType
from accounting.tasks import sync_contacts
from moneybird.administration import Administration
from new_customers.models import NewCustomer
from tickets.models import Ticket


def get_contact_data(pk, **kwargs):
    """A contact like Moneybird sends it."""
    empty = (
        "company_name firstname lastname address1 address2 zipcode city phone "
        "customer_id tax_number chamber_of_commerce bank_account attention email "
        "send_invoices_to_attention send_invoices_to_email send_estimates_to_attention "
        "send_estimates_to_email sepa_iban sepa_iban_account_name sepa_bic "
        "sepa_mandate_id sales_invoices_url"
    )
    return (
        dict.fromkeys(empty.split(), "")
        | {
            "id": str(pk),
            "country": "NL",
            "email_ubl": False,
            "sepa_active": False,
            "sepa_mandate_date": None,
            "sepa_sequence_type": "RCUR",
            "tax_number_valid": None,
            "moneybird_payments_mandate": False,
        }
        | kwargs
    )


class MoneybirdTestCase(TestCase):
    def setUp(self):
        self.administration = mock.Mock(spec=Administration)
        for module in (
            "accounting.models.contact",
            "accounting.tasks",
            "moneybird.resource_types",
        ):
            patch = mock.patch(
                f"{module}.get_moneybird_administration",
                return_value=self.administration,
            )
            patch.start()
            self.addCleanup(patch.stop)


class ReceiveTest(MoneybirdTestCase):
    def receive(self, pk, **kwargs):
        data = get_contact_data(pk, **kwargs)
        return ContactResourceType.process_webhook_event(pk, data, "contact_changed")

    def test_contact_is_the_same_as_on_moneybird(self):
        self.receive("1", lastname="Old")
        self.receive("1", lastname="New", sepa_mandate_date="2026-01-02")
        contact = Contact.objects.get()
        self.assertEqual(contact.last_name, "New")
        self.assertEqual(contact.sepa_mandate_date, date(2026, 1, 2))

    def test_nothing_is_saved_without_a_change(self):
        self.receive("1", lastname="Schumann")
        with mock.patch.object(Contact, "save") as save:
            self.receive("1", lastname="Schumann")
        save.assert_not_called()

    def test_mandates(self):
        for name in ("moneybird_payments_mandate", "sepa_active"):
            with self.subTest(name):
                self.assertFalse(self.receive("1").has_mandate)
                self.assertTrue(self.receive("1", **{name: True}).has_mandate)

    def test_gone_contacts_are_kept_if_they_are_used(self):
        used = self.receive("1", lastname="Schumann")
        self.receive("2", lastname="Brahms")
        Ticket.objects.create(description="", contact=used)
        for pk in ("1", "2", "3"):
            ContactResourceType.process_webhook_event(pk, None, "contact_destroyed")
        self.assertEqual(Contact.objects.get(), used)

    def test_subscription_without_reference(self):
        data = {"id": "1", "reference": None, "contact_id": None}
        subscription = SubscriptionResourceType.save_from_moneybird(data)
        self.assertEqual(subscription.reference, "")

    def test_subscription_of_an_unknown_contact(self):
        data = {"id": "1", "reference": "V1", "contact_id": "5"}
        self.administration.get.return_value = get_contact_data(5, lastname="Joachim")
        subscription = SubscriptionResourceType.save_from_moneybird(data)
        self.administration.get.assert_called_once_with("contacts/5")
        self.assertEqual(subscription.contact.last_name, "Joachim")


class SyncContactsTest(MoneybirdTestCase):
    def setUp(self):
        super().setUp()
        self.active, self.archived, self.listed_merged = set(), set(), set()
        self.administration.get.side_effect = self.get
        self.administration.post.side_effect = self.post

    def get(self, path, params=None, timeout=None):
        if path == "contacts/synchronization":
            pks = self.active
            if params:
                pks = self.active | self.archived | self.listed_merged
            return [{"id": str(pk), "version": 1} for pk in sorted(pks)]
        pk = int(path.removeprefix("contacts/"))
        if pk not in self.active:
            raise Administration.NotFound(404)
        return get_contact_data(pk)

    def post(self, path, data, timeout=None):
        return [
            get_contact_data(pk, lastname="New", archived=int(pk) in self.archived)
            for pk in data["ids"]
        ]

    def get_ids(self):
        return set(Contact.objects.values_list("moneybird_id", flat=True))

    def test_every_contact_is_fetched(self):
        known = Contact.objects.create(last_name="Old", moneybird_id=1)
        self.active = set(range(1, 101))
        self.archived = {101}
        sync_contacts.call()
        self.assertEqual(self.administration.post.call_count, 2)
        self.assertEqual(Contact.objects.filter(last_name="New").count(), 101)
        known.refresh_from_db()
        self.assertEqual(known.last_name, "New")

    def test_gone_contacts_are_deleted(self):
        self.active, self.archived, self.listed_merged = {1}, {2}, {3}
        for pk in (1, 2, 3, 4, 5):
            Contact.objects.create(moneybird_id=pk)
        new = Contact.objects.create(last_name="Not on Moneybird yet")
        used = Contact.objects.get(moneybird_id=5)
        Ticket.objects.create(description="", contact=used)
        sync_contacts.call()
        self.assertEqual(self.get_ids(), {1, 2, 5, new.moneybird_id})

    def test_an_incomplete_list_deletes_nothing(self):
        self.active = {1, 2}
        for pk in self.active:
            Contact.objects.create(moneybird_id=pk)
        self.administration.get.side_effect = lambda path, **kwargs: (
            [] if path == "contacts/synchronization" else self.get(path)
        )
        sync_contacts.call()
        self.assertEqual(self.get_ids(), {1, 2})

    def test_a_few_are_looked_up_each_night(self):
        for pk in (1, 2, 3):
            Contact.objects.create(moneybird_id=pk)
        with mock.patch("accounting.tasks.MAX_CHECKED_PER_NIGHT", 2):
            sync_contacts.call()
            self.assertEqual(Contact.objects.count(), 1)
            sync_contacts.call()
        self.assertFalse(Contact.objects.exists())

    def test_nothing_is_deleted_if_moneybird_fails(self):
        Contact.objects.create(moneybird_id=1)

        def get(path, **kwargs):
            if path == "contacts/synchronization":
                return []
            raise Administration.Throttled(429)

        self.administration.get.side_effect = get
        sync_contacts.call()
        self.assertEqual(self.get_ids(), {1})

    def test_one_failure_does_not_stop_the_rest(self):
        self.active = {1, 2}
        Contact.objects.create(moneybird_id=3)
        self.administration.post.side_effect = None
        self.administration.post.return_value = [{"id": "1"}, get_contact_data(2)]
        with self.assertLogs("accounting.tasks", level="ERROR") as logs:
            sync_contacts.call()
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self.get_ids(), {2, 3})

    def test_failure_is_reported(self):
        self.administration.get.side_effect = Administration.ServerError(500)
        with self.assertLogs("accounting.tasks", level="ERROR"):
            sync_contacts.call()


class PushTest(MoneybirdTestCase):
    def test_only_changed_details_are_sent(self):
        contact = Contact.objects.create(
            last_name="Schumann", phone="1", email="old@example.com", moneybird_id=1
        )
        ticket = NewCustomer.objects.create(
            description="",
            contact=contact,
            changed_details={"email": "new@example.com"},
        )
        self.administration.patch.return_value = get_contact_data(
            1, lastname="Wieck", email="new@example.com"
        )
        ticket.accept_changed_details()
        self.administration.patch.assert_called_once_with(
            "contacts/1",
            {
                "contact": {
                    "send_invoices_to_email": "new@example.com",
                    "send_estimates_to_email": "new@example.com",
                }
            },
        )
        contact.refresh_from_db()
        self.assertEqual(contact.last_name, "Wieck")
        self.assertEqual(contact.email, "new@example.com")

    def test_nothing_changes_if_moneybird_fails(self):
        contact = Contact.objects.create(phone="1", moneybird_id=1)
        details = {"phone": "2"}
        ticket = NewCustomer.objects.create(
            description="", contact=contact, changed_details=details
        )
        self.administration.patch.side_effect = Administration.ServerError(500)
        with self.assertRaises(Administration.ServerError):
            ticket.accept_changed_details()
        contact.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(contact.phone, "1")
        self.assertEqual(ticket.changed_details, details)

    def test_new_contact_is_created_once(self):
        contact = Contact.objects.create(last_name="Schumann")
        self.administration.post.return_value = get_contact_data(
            1, lastname="Schumann", customer_id="16000"
        )
        ticket = NewCustomer.objects.create(description="", contact=contact)
        ticket.save()
        self.administration.post.assert_called_once()
        path, data = self.administration.post.call_args.args
        self.assertEqual(path, "contacts")
        self.assertEqual(data["contact"]["lastname"], "Schumann")
        self.assertNotIn("sepa_active", data["contact"])
        contact.refresh_from_db()
        self.assertEqual((contact.moneybird_id, contact.customer_id), (1, "16000"))

    def test_webhook_was_faster(self):
        contact = Contact.objects.create(last_name="Schumann")
        Contact.objects.create(last_name="Schumann", moneybird_id=1)
        self.administration.post.return_value = get_contact_data(1)
        contact.push_to_moneybird()
        self.assertEqual(Contact.objects.get(), contact)

    def test_other_errors_delete_nothing(self):
        contact = Contact.objects.create(last_name="Schumann", moneybird_id=1)
        self.administration.patch.return_value = get_contact_data(1, country=None)
        with self.assertRaises(IntegrityError):
            contact.push_to_moneybird(["phone"])
        self.assertEqual(Contact.objects.get().last_name, "Schumann")


class AdminTest(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser("admin", "a@example.com", "x")
        self.client.force_login(user)

    def test_details_of_a_contact_are_only_text(self):
        script = "<script>alert(1)</script>"
        contact = Contact.objects.create(email=script, sales_invoices_url=script)
        url = reverse("admin:accounting_contact_change", args=[contact.pk])
        response = self.client.get(url)
        self.assertNotContains(response, script)
        self.assertContains(response, "&lt;script&gt;alert(1)")
        self.assertNotIn(script, admin.site.get_model_admin(Contact)._email(contact))

    def test_only_changed_on_moneybird(self):
        contact = Contact.objects.create(last_name="Schumann", moneybird_id=1)
        subscription = Subscription.objects.create(
            reference="V1", moneybird_id=1, contact=contact
        )
        for obj in (contact, subscription):
            with self.subTest(obj):
                name = f"admin:accounting_{obj._meta.model_name}"
                url = reverse(f"{name}_change", args=[obj.pk])
                self.assertEqual(self.client.get(url).status_code, 200)
                self.assertEqual(self.client.post(url, {}).status_code, 403)
                response = self.client.get(reverse(f"{name}_changelist"))
                self.assertContains(response, obj.moneybird_url)
