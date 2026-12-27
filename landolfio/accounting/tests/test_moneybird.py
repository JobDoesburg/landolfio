from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from accounting.models import Contact, Subscription
from accounting.models.contact import ContactResourceType
from accounting.models.subscription import SubscriptionResourceType
from moneybird.administration import Administration
from moneybird.resource_types import get_moneybird_resources
from moneybird.synchronization import MoneybirdSync

ADMINISTRATION = "moneybird.resource_types.get_moneybird_administration"


class SynchronizationTest(TestCase):
    def setUp(self):
        self.administration = mock.Mock(spec=Administration)
        patch = mock.patch(ADMINISTRATION, return_value=self.administration)
        patch.start()
        self.addCleanup(patch.stop)
        self.known = Contact.objects.create(last_name="Schumann", moneybird_id=1)
        self.new = Contact.objects.create(last_name="Brahms")

    def push(self):
        MoneybirdSync(self.administration).push_unsynced(ContactResourceType)

    def test_nothing_is_lost_when_moneybird_is_unavailable(self):
        for error in (
            Administration.ServerError(500),
            Administration.Throttled(429),
            Administration.ConnectionError("Read timed out"),
            Administration.NotFound(404),
            Administration.InvalidData(422),
        ):
            for method in ("get", "post", "patch"):
                getattr(self.administration, method).side_effect = error
            with self.subTest(error=error), self.assertLogs(level="ERROR"):
                self.push()
            self.assertCountEqual(Contact.objects.all(), [self.known, self.new])
            self.assertFalse(Contact.objects.exclude(_synced_with_moneybird=False))

    def test_only_what_is_gone_on_moneybird_is_deleted(self):
        Contact.objects.create(last_name="Joachim", moneybird_id=3)
        self.administration.get.return_value = [{"id": "1", "version": 0}]
        MoneybirdSync(self.administration).sync_resource_type(ContactResourceType)
        self.assertCountEqual(Contact.objects.all(), [self.known, self.new])

    def test_everything_at_once(self):
        Contact.objects.update(_synced_with_moneybird=True)
        self.administration.get.return_value = [{"id": "1", "version": 0}]
        MoneybirdSync(self.administration).perform_sync(get_moneybird_resources())
        self.assertEqual(Contact.objects.count(), 2)
        self.administration.post.assert_not_called()
        self.administration.patch.assert_not_called()


class SaveTest(TestCase):
    def test_other_errors_delete_nothing(self):
        subscription = Subscription.objects.create(reference="V1", moneybird_id=1)
        subscription.reference = None
        with self.assertRaises(IntegrityError):
            subscription.save(received_from_moneybird=True)
        self.assertEqual(Subscription.objects.get().reference, "V1")

    def test_same_contact_received_twice(self):
        known = Contact.objects.create(last_name="Old", moneybird_id=1)
        subscription = Subscription.objects.create(reference="V1", contact=known)
        Contact(last_name="New", moneybird_id=1).save(received_from_moneybird=True)
        self.assertEqual(Contact.objects.get().last_name, "New")
        subscription.refresh_from_db()
        self.assertEqual(subscription.contact, known)

    def test_contact_that_already_arrived_in_another_way(self):
        contact = Contact.objects.create(last_name="Schumann")
        Contact.objects.create(last_name="Schumann", moneybird_id=1)
        contact.moneybird_id = 1
        contact.save(received_from_moneybird=True)
        self.assertEqual(Contact.objects.get(), contact)

    def test_subscription_without_reference(self):
        data = {"id": "1", "reference": None, "contact_id": None}
        subscription = SubscriptionResourceType.update_from_moneybird(data)[0]
        self.assertEqual(subscription.reference, "")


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

    def test_subscriptions_are_only_changed_on_moneybird(self):
        subscription = Subscription.objects.create(reference="V1", moneybird_id=1)
        url = reverse("admin:accounting_subscription_change", args=[subscription.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {"reference": "V2"}).status_code, 403)
