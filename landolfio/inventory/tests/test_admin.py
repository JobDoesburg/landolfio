from datetime import date

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from inventory.models.asset import Asset
from inventory.models.attachment import Attachment
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.location import Location
from inventory.models.remarks import Remark


class AssetAdminTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("admin", password="x")
        cls.category = Category.objects.create(name="Violins", name_singular="violin")
        cls.size = Size.objects.create(name="4/4")
        cls.collection = Collection.objects.create(name="Main", commerce=True)
        cls.list_url = reverse("admin:inventory_asset_changelist")

    def setUp(self):
        self.client.force_login(self.admin)

    def create_asset(self, name):
        shop = Location.objects.create(name=f"Shop {name}")
        asset = Asset.objects.create(
            name=name,
            category=self.category,
            size=self.size,
            collection=self.collection,
            local_status="available",
            location=Location.objects.create(name="Cupboard", parent=shop),
        )
        self.add_details(asset)
        return asset

    def add_details(self, asset):
        asset.create_status_change("available", date(2026, 1, 1))
        Remark.objects.create(asset=asset, remark="Nice")
        Attachment.objects.create(asset=asset, attachment="contract.pdf")

    def count_queries(self, url, params=None):
        with CaptureQueriesContext(
            connection,
        ) as queries:
            response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        return len(queries)

    def change_url(self, asset):
        return reverse("admin:inventory_asset_change", args=[asset.pk])

    def get_form_data(self, asset):
        context = self.client.get(self.change_url(asset)).context
        forms = [context["adminform"].form]
        for inline in context["inline_admin_formsets"]:
            forms += [inline.formset.management_form, *inline.formset.initial_forms]
        return {
            field.html_name: "" if field.value() is None else field.value()
            for form in forms
            for field in form
            if field.value() is not False and field.name != "attachment"
        }

    def save(self, asset, **data):
        response = self.client.post(
            self.change_url(asset), {**self.get_form_data(asset), **data}
        )
        self.assertRedirects(response, self.list_url)
        return Asset.objects.get(pk=asset.pk)

    def test_list_does_not_need_more_queries_for_more_assets(self):
        self.create_asset("V1")
        self.create_asset("V2")
        for params in (None, {"q": "violin"}, {"o": "-12"}):
            with self.subTest(params=params):
                before = self.count_queries(self.list_url, params)
                for _ in range(3):
                    self.create_asset(f"V{Asset.objects.count() + 1}")
                self.assertEqual(self.count_queries(self.list_url, params), before)

    def test_change_page_does_not_need_more_queries_for_more_details(self):
        asset = self.create_asset("V1")
        before = self.count_queries(self.change_url(asset))
        for _ in range(3):
            self.add_details(asset)
        self.assertEqual(self.count_queries(self.change_url(asset)), before)

    def test_list_shows_the_latest_status_and_the_number_of_attachments(self):
        asset = self.create_asset("V1")
        Attachment.objects.create(asset=asset, attachment="second.pdf")
        asset.create_status_change("sold", date(2026, 3, 1))
        asset.create_status_change("issued_rent", date(2026, 2, 1))
        asset.create_status_change(None, date(2026, 4, 1))
        Asset.objects.create(
            name="V2", collection=self.collection, local_status="amortized"
        )
        result_list = self.client.get(self.list_url).context["cl"].result_list
        self.assertEqual(
            {a.name: (a.current_status, a.shown_attachment_count) for a in result_list},
            {"V1": ("sold", 2), "V2": ("amortized", 0)},
        )

    def test_changing_a_status_clears_the_location(self):
        asset = self.save(
            self.create_asset("V1"), **{"status_changes-0-new_status": "sold"}
        )
        self.assertEqual(asset.current_status, "sold")
        self.assertIsNone(asset.location)

    def test_adding_a_status_clears_the_location(self):
        asset = self.save(
            self.create_asset("V1"),
            **{
                "status_changes-TOTAL_FORMS": 2,
                "status_changes-1-new_status": "sold",
                "status_changes-1-status_date": "2026-02-01",
            },
        )
        self.assertEqual(asset.current_status, "sold")
        self.assertIsNone(asset.location)

    def test_other_changes_keep_the_status_and_location(self):
        before = self.create_asset("V1")
        asset = self.save(
            before, name="V1A", **{"status_changes-0-comments": "Checked"}
        )
        self.assertEqual(asset.name, "V1A")
        self.assertEqual(asset.current_status, "available")
        self.assertEqual(asset.location, before.location)
        self.assertEqual(asset.status_changes.get().comments, "Checked")
