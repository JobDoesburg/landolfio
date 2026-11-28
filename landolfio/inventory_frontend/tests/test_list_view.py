from datetime import date

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from inventory.models.asset import Asset
from inventory.models.asset_property import AssetProperty, AssetPropertyValue
from inventory.models.attachment import Attachment
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.models.location import Location
from inventory.models.status_change import StatusChange
from inventory.models.status_type import StatusType


class AssetListViewQueryCountTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="admin", password="password", email="admin@example.com"
        )
        self.client.force_login(self.user)
        self.category = Category.objects.create(name="Violins", name_singular="violin")
        self.collection = Collection.objects.create(name="Main")
        root = Location.objects.create(name="Shop")
        middle = Location.objects.create(name="Room", parent=root)
        self.location = Location.objects.create(name="Shelf", parent=middle)
        self.property = AssetProperty.objects.create(name="Maker", slug="maker")
        self.property.categories.add(self.category)
        self.counter = 0

    def _create_assets(self, count, **kwargs):
        for _ in range(count):
            self.counter += 1
            asset = Asset.objects.create(
                name=f"A{self.counter}",
                category=self.category,
                collection=self.collection,
                location=self.location,
                local_status="maintenance_in_house",
                **kwargs,
            )
            Attachment.objects.create(asset=asset, attachment=f"a{self.counter}.jpg")
            Attachment.objects.create(asset=asset, attachment=f"b{self.counter}.jpg")
            AssetPropertyValue.objects.create(
                asset=asset, property=self.property, value="Stradivarius"
            )
            StatusChange.objects.create(
                asset=asset, new_status="available", status_date=date.today()
            )

    def _count_queries(self, params=None):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse("inventory_frontend:list"), params)
        self.assertEqual(response.status_code, 200)
        return len(ctx.captured_queries), response

    def test_query_count_does_not_grow_with_assets(self):
        self._create_assets(2)
        few, _ = self._count_queries()
        self._create_assets(4)
        many, response = self._count_queries()
        self.assertEqual(few, many)
        self.assertEqual(len(response.context["assets"]), 6)
        self.assertContains(response, "Shop › Room › Shelf")

    def test_query_count_does_not_grow_with_assets_when_searching(self):
        self._create_assets(2)
        few, _ = self._count_queries({"q": "A"})
        self._create_assets(4)
        many, _ = self._count_queries({"q": "A"})
        self.assertEqual(few, many)

    def test_current_status_uses_annotation(self):
        self._create_assets(1)
        _, response = self._count_queries()
        asset = response.context["assets"][0]
        self.assertEqual(asset.current_status, "available")

    def _create_disposed_moneybird_assets(self, count):
        for _ in range(count):
            self._create_assets(
                1, moneybird_asset_id=1000 + self.counter, disposal="divested"
            )
            self._create_assets(
                1, moneybird_asset_id=1000 + self.counter, disposal="out_of_use"
            )

    def test_query_count_does_not_grow_with_disposed_moneybird_assets(self):
        StatusType.objects.update_or_create(
            slug="divested",
            defaults={"name": "Verkocht", "background_color": "grey"},
        )
        StatusType.objects.update_or_create(
            slug="out_of_use",
            defaults={"name": "Afgeschreven", "background_color": "black"},
        )
        self._create_disposed_moneybird_assets(1)
        few, _ = self._count_queries({"q": "A"})
        self._create_disposed_moneybird_assets(2)
        many, response = self._count_queries({"q": "A"})
        self.assertEqual(few, many)
        self.assertEqual(len(response.context["assets"]), 6)
        self.assertContains(response, "Verkocht")
        self.assertContains(response, "Afgeschreven")
        self.assertContains(response, "bg-secondary")
        self.assertContains(response, "bg-dark")
