from datetime import date

from django.test import TestCase

from accounting.models import Subscription
from inventory.models.asset import Asset
from inventory.models.asset_on_document_line import AssetSubscription
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.tasks import link_subscriptions_to_assets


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
