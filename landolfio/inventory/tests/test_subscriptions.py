from datetime import date
from unittest import mock

from django.test import TestCase

from accounting.models import Contact, Subscription
from inventory.models.asset import Asset
from inventory.models.asset_on_document_line import AssetSubscription
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.tasks import link_subscriptions_to_assets, sync_subscriptions
from moneybird.administration import Administration


class LinkSubscriptionTest(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Cellos", name_singular="cello")
        self.collection = Collection.objects.create(name="Main", commerce=True)
        for name in ("C123", "CS45", "99V1"):
            self.create_asset(name)

    def create_asset(self, name):
        return Asset.objects.create(
            name=name, category=self.category, collection=self.collection
        )

    def create_subscription(self, reference):
        return Subscription.objects.create(
            reference=reference, start_date=date(2026, 1, 1)
        )

    def get_names(self, subscription):
        links = subscription.assets.order_by("asset__name")
        return list(links.values_list("asset__name", flat=True))

    def test_numbers_in_the_reference(self):
        for reference, names in (
            ("C123, CS45", ["C123", "CS45"]),
            ("c 123 + CS-45 4/4", ["C123", "CS45"]),
            ("99V1, C999", ["99V1"]),
            ("Cello", []),
            ("-", []),
        ):
            with self.subTest(reference):
                subscription = self.create_subscription(reference)
                self.assertEqual(self.get_names(subscription), names)

    def test_links_follow_the_reference(self):
        subscription = self.create_subscription("C123, CS45")
        old_link = AssetSubscription.objects.create(
            asset=Asset.objects.get(name="99V1"), subscription=subscription, value=10
        )
        subscription.reference = "CS45"
        subscription.save()
        self.assertEqual(self.get_names(subscription), ["99V1", "CS45"])
        self.assertTrue(AssetSubscription.objects.filter(pk=old_link.pk).exists())

    def test_assets_that_are_added_later(self):
        subscription = self.create_subscription("C124")
        self.assertEqual(self.get_names(subscription), [])
        self.create_asset("C124")
        link_subscriptions_to_assets.call()
        self.assertEqual(self.get_names(subscription), ["C124"])


class SyncSubscriptionsTest(TestCase):
    def setUp(self):
        self.administration = mock.Mock(spec=Administration)
        for module in ("inventory.tasks", "moneybird.resource_types"):
            patch = mock.patch(
                f"{module}.get_moneybird_administration",
                return_value=self.administration,
            )
            patch.start()
            self.addCleanup(patch.stop)
        self.contact = Contact.objects.create(last_name="Schumann", moneybird_id=1)

    def get_data(self, pk, **kwargs):
        return {
            "id": str(pk),
            "contact_id": "1",
            "reference": f"V{pk}",
            "start_date": "2026-01-01",
            "end_date": None,
            "cancelled_at": None,
            **kwargs,
        }

    def test_missed_subscriptions_are_fetched(self):
        known = Subscription.objects.create(reference="V1", moneybird_id=1)
        page = [{"id": "9", "subscription": self.get_data(pk)} for pk in range(1, 101)]
        self.administration.get.side_effect = [
            page,
            [{"id": "9", "subscription": self.get_data(101)}, {"id": "9"}],
        ]
        sync_subscriptions.call()
        self.assertEqual(Subscription.objects.count(), 101)
        subscription = Subscription.objects.get(moneybird_id=101)
        self.assertEqual(subscription.contact, self.contact)
        self.assertEqual(subscription.start_date, date(2026, 1, 1))
        known.refresh_from_db()
        self.assertEqual(known.contact, self.contact)

    def test_running_subscriptions_are_updated(self):
        known = Subscription.objects.create(reference="V1", moneybird_id=1)
        data = self.get_data(1, reference="V2", end_date="2099-02-01")
        self.administration.get.return_value = [{"id": "9", "subscription": data}]
        sync_subscriptions.call()
        known.refresh_from_db()
        self.assertEqual(known.reference, "V2")
        self.assertEqual(known.end_date, date(2099, 2, 1))
        self.administration.get.return_value = []
        self.administration.get.side_effect = [[], data | {"end_date": "2026-01-31"}]
        sync_subscriptions.call()
        known.refresh_from_db()
        self.assertEqual(known.end_date, date(2026, 1, 31))

    def test_missed_endings_are_fetched(self):
        running = Subscription.objects.create(reference="V1", moneybird_id=1)
        ended = Subscription.objects.create(
            reference="V2", moneybird_id=2, end_date=date(2025, 1, 1)
        )
        self.administration.get.side_effect = [
            [],
            self.get_data(1, end_date="2026-02-01"),
        ]
        sync_subscriptions.call()
        self.administration.get.assert_called_with("subscriptions/1")
        self.assertCountEqual(Subscription.objects.all(), [running, ended])
        running.refresh_from_db()
        self.assertEqual(running.end_date, date(2026, 2, 1))

    def test_one_failure_does_not_stop_the_rest(self):
        for pk in (1, 2):
            Subscription.objects.create(reference=f"V{pk}", moneybird_id=pk)
        self.administration.get.side_effect = [
            [],
            Administration.ServerError(500),
            self.get_data(2, end_date="2026-02-01"),
        ]
        with self.assertLogs("inventory.tasks", level="ERROR"):
            sync_subscriptions.call()
        self.assertEqual(Subscription.objects.filter(end_date=None).count(), 1)

    def test_gone_subscriptions_are_deleted(self):
        Subscription.objects.create(reference="V1", moneybird_id=1)
        self.administration.get.side_effect = [[], Administration.NotFound(404)]
        sync_subscriptions.call()
        self.assertFalse(Subscription.objects.exists())

    def test_nothing_changes_when_moneybird_is_unavailable(self):
        Subscription.objects.create(reference="V1", moneybird_id=1)
        self.administration.get.side_effect = Administration.ServerError(500)
        with self.assertLogs("inventory.tasks", level="ERROR"):
            sync_subscriptions.call()
        self.administration.get.assert_called_once()
        self.assertEqual(Subscription.objects.count(), 1)

    def test_waits_for_moneybird_after_too_many_requests(self):
        Subscription.objects.create(reference="V1", moneybird_id=1)
        self.administration.get.side_effect = [
            [],
            Administration.Throttled(429),
            self.get_data(1, end_date="2026-02-01"),
        ]
        with mock.patch("inventory.tasks.time.sleep") as sleep:
            sync_subscriptions.call()
        sleep.assert_called_once()
        self.assertEqual(Subscription.objects.get().end_date, date(2026, 2, 1))

    def test_stops_if_moneybird_keeps_refusing(self):
        for pk in (1, 2):
            Subscription.objects.create(reference=f"V{pk}", moneybird_id=pk)
        throttled = Administration.Throttled(429)
        self.administration.get.side_effect = [[], throttled, throttled]
        with (
            mock.patch("inventory.tasks.time.sleep") as sleep,
            self.assertLogs("inventory.tasks", level="ERROR"),
        ):
            sync_subscriptions.call()
        sleep.assert_called_once()
