from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from inventory.models.asset import Asset
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.location import Location


class FrontendTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="admin", password="password", email="admin@example.com"
        )
        self.client.force_login(self.user)
        self.violins = Category.objects.create(name="Violins", name_singular="violin")
        self.cellos = Category.objects.create(name="Cellos", name_singular="cello")
        self.basses = Category.objects.create(name="Basses", name_singular="bass")
        self.size = Size.objects.create(name="4/4")
        self.collection = Collection.objects.create(name="Main", commerce=True)
        self.shop = Location.objects.create(name="Shop")
        self.cupboard = Location.objects.create(name="Cupboard", parent=self.shop)
        self.attic = Location.objects.create(name="Attic")

    def create_asset(self, name, status="available", **kwargs):
        kwargs.setdefault("category", self.violins)
        kwargs.setdefault("collection", self.collection)
        asset = Asset.objects.create(name=name, local_status=status, **kwargs)
        asset.create_status_change(new_status=status, status_date=date(2026, 1, 1))
        return asset

    def url(self, name, *args):
        return reverse(f"inventory_frontend:{name}", args=args)

    def get_names(self, params=None):
        response = self.client.get(self.url("list"), params)
        self.assertEqual(response.status_code, 200)
        return [asset.name for asset in response.context["assets"]]
