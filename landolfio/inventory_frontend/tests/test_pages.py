import io
import shutil
import tempfile
import zipfile
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation
from PIL import Image

from accounting.models.contact import Contact
from inventory.models.asset import Asset
from inventory.models.asset_property import (
    AssetProperty,
    AssetPropertyType,
    AssetPropertyValue,
)
from inventory.models.attachment import Attachment
from inventory.models.category import Category
from inventory.models.location_check import LocationCheck
from inventory.models.remarks import Remark
from inventory.models.status_change import StatusChange
from inventory.models.status_type import StatusType
from inventory_frontend.tests.base import FrontendTestCase
from inventory_frontend.views.workshop import format_duration
from scantags.models import ScanTag
from tickets.models import Ticket, TicketType

MEDIA_ROOT = tempfile.mkdtemp()


class AssetDetailTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.asset = self.create_asset("V1", location=self.cupboard, location_nr=4)
        self.detail_url = self.url("detail", self.asset.pk)

    def test_location_is_cleared_when_rented_out(self):
        contact = Contact.objects.create(first_name="Clara", last_name="Schumann")
        self.client.post(
            self.detail_url,
            {
                "action": "create_status_change",
                "new_status": "issued_rent",
                "status_date": "2026-06-01",
                "contact_name": str(contact),
                "contact_id": contact.pk,
            },
        )
        asset = Asset.objects.get(pk=self.asset.pk)
        self.assertEqual(asset.current_status, "issued_rent")
        self.assertIsNone(asset.location)
        self.assertIsNone(asset.location_nr)
        self.assertEqual(self.client.get(self.detail_url).context["holder"], contact)

    def test_location_can_be_cleared(self):
        self.client.post(self.detail_url, {"action": "update_all", "new_location": ""})
        self.asset.refresh_from_db()
        self.assertIsNone(self.asset.location)
        self.assertIsNone(self.asset.location_nr)

    def test_unknown_contact_is_refused(self):
        self.client.post(
            self.detail_url,
            {
                "action": "create_status_change",
                "new_status": "issued_rent",
                "status_date": "2026-06-01",
                "contact_name": "Somebody",
            },
        )
        self.assertEqual(self.asset.status_changes.count(), 1)

    def test_invalid_property_value_does_not_crash(self):
        weight = AssetProperty.objects.create(
            name="Weight", slug="weight", property_type=AssetPropertyType.NUMBER
        )
        weight.categories.add(self.violins)
        response = self.client.post(
            self.detail_url,
            {"action": "update_all", "property_weight": "heavy"},
            follow=True,
        )
        self.assertContains(response, "Weight:")
        self.assertFalse(AssetPropertyValue.objects.exists())

    def test_timeline_shows_remarks_and_tickets(self):
        self.client.post(
            self.detail_url, {"action": "add_remark", "new_remark": "Crack in top"}
        )
        ticket = Ticket.objects.create(
            ticket_type=TicketType.objects.create(name="Repair"), description="Bridge"
        )
        ticket.assets.add(self.asset)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "Crack in top")
        self.assertContains(response, "Bridge")
        remark = Remark.objects.get()
        self.client.post(
            self.detail_url, {"action": "delete_remark", "remark_id": remark.pk}
        )
        self.assertFalse(Remark.objects.exists())

    def test_deleting_a_status_change_only_for_this_asset(self):
        other = self.create_asset("V2").status_changes.get()
        own = self.asset.status_changes.get()
        for change in (other, own):
            self.client.post(
                self.detail_url,
                {"action": "delete_status_change", "status_change_id": change.pk},
            )
        self.assertEqual(list(StatusChange.objects.all()), [other])

    def test_list_is_remembered(self):
        self.create_asset("C1", category=self.cellos)
        for name in ("V2", "V3"):
            self.create_asset(name)
        query = f"category={self.violins.pk}&sort=name"
        asset = Asset.objects.get(name="V2")
        url = reverse(
            "inventory_frontend:detail", args=[asset.pk], query={"list": query}
        )
        context = self.client.get(url).context
        self.assertEqual(context["previous_asset"].name, "V1")
        self.assertEqual(context["next_asset"].name, "V3")
        self.assertEqual(context["list_count"], 3)
        self.assertEqual(
            context["back_url"], f"{self.url('list')}?{query}#asset-{asset.pk}"
        )
        response = self.client.post(url, {"action": "update_all", "listing_price": "9"})
        self.assertRedirects(response, url)

    @patch.object(Asset, "dispose_on_moneybird")
    def test_disposal_is_only_synced_when_asked(self, sync):
        Asset.objects.filter(pk=self.asset.pk).update(moneybird_asset_id=5)
        data = {
            "action": "create_status_change",
            "new_status": "sold",
            "status_date": "2026-06-01",
        }
        self.client.post(self.detail_url, data)
        sync.assert_not_called()
        self.client.post(self.detail_url, {**data, "sync_to_moneybird": "true"})
        sync.assert_called_once()

    @patch.object(Asset, "refresh_from_moneybird", return_value=None)
    def test_moneybird_is_refreshed_after_loading(self, refresh):
        Asset.objects.filter(pk=self.asset.pk).update(
            moneybird_asset_id=5, moneybird_data={"name": "V1"}
        )
        panel_url = self.url("moneybird_panel", self.asset.pk)
        self.assertContains(self.client.get(self.detail_url), panel_url)
        refresh.assert_not_called()
        response = self.client.post(panel_url)
        refresh.assert_called_once()
        self.assertNotContains(response, "hx-post")

    @patch.object(Asset, "refresh_from_moneybird", return_value=None)
    def test_moneybird_panel_tells_why_there_are_no_new_details(self, refresh):
        Asset.objects.filter(pk=self.asset.pk).update(
            moneybird_asset_id=5, moneybird_data={"name": "V1"}
        )
        panel_url = self.url("moneybird_panel", self.asset.pk)
        context = self.client.post(panel_url).context
        self.assertTrue(context["refresh_failed"])
        self.assertFalse(context["removed"])

        def remove(asset):
            asset.moneybird_asset_id = None

        with patch.object(Asset, "refresh_from_moneybird", remove):
            context = self.client.post(panel_url).context
        self.assertFalse(context["refresh_failed"])
        self.assertTrue(context["removed"])

    def test_linking_to_an_unknown_moneybird_asset(self):
        def remove(asset):
            asset.moneybird_asset_id = None
            asset.save(update_fields=["moneybird_asset_id"])

        with patch.object(Asset, "refresh_from_moneybird", remove):
            response = self.client.post(
                self.url("link_moneybird", self.asset.pk),
                {"moneybird_asset_id": "123"},
                follow=True,
            )
        self.assertEqual([m[0] for m in self._get_messages(response)], ["error"])
        self.asset.refresh_from_db()
        self.assertIsNone(self.asset.moneybird_asset_id)

    def test_failed_reorder_is_reported(self):
        response = self.client.post(
            self.url("attachment_reorder", self.asset.pk),
            "not json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_scan_during_a_stock_check_shows_the_result(self):
        self.client.post(self.url("location_check_start", self.cupboard.pk))
        check = LocationCheck.objects.get()
        elsewhere = self.create_asset("V8", location=self.attic)
        for code, state in (("V1", "found"), ("V8", "unexpected"), ("X", "unknown")):
            with self.subTest(code):
                response = self.client.post(
                    self.url("location_check", check.pk),
                    {"action": "scan", "code": code},
                    headers={"HX-Request": "true"},
                )
                self.assertContains(response, f'data-scan-result="{state}"')
                self.assertNotContains(response, "<html")
        response = self.client.post(
            self.url("location_check", check.pk),
            {"action": "move", "asset": "V8", "location": self.cupboard.pk},
            headers={"HX-Request": "true"},
        )
        self.assertContains(response, "alert-success")
        elsewhere.refresh_from_db()
        self.assertEqual(elsewhere.location, self.cupboard)

    def test_numbers_can_be_typed_in_every_way(self):
        asset = self.create_asset("C12", category=self.cellos, location=self.attic)
        registration = self.create_asset("R92-VJ09", location=self.attic)
        self.client.post(self.url("location_check_start", self.cupboard.pk))
        check_url = self.url("location_check", LocationCheck.objects.get().pk)
        for code, expected in (
            ("C-12", asset),
            ("c 12", asset),
            ("R92", registration),
        ):
            with self.subTest(code):
                response = self.client.get(self.url("photos"), {"code": code})
                self.assertRedirects(response, self.url("photo_session", expected.pk))
                response = self.client.post(
                    check_url,
                    {"action": "scan", "code": code},
                    headers={"HX-Request": "true"},
                )
                self.assertContains(response, 'data-scan-result="unexpected"')
                response = self.client.get(self.url("in_house"), {"q": code})
                self.assertContains(response, expected.name)

    def test_a_number_is_used_only_once(self):
        self.create_asset("V12")
        old = self.create_asset("Viool van opa")
        data = {
            "category": self.violins.pk,
            "collection": self.collection.pk,
            "initial_status": "available",
        }
        for name in ("V12", "v12", "V 12", "V-12"):
            with self.subTest(name):
                response = self.client.post(self.url("create"), {**data, "name": name})
                self.assertTrue(response.context["form"].errors["name"])
        self.client.post(self.url("create"), {**data, "name": " v 13 "})
        self.assertTrue(Asset.objects.filter(name="V 13").exists())
        update_url = self.url("update", old.pk)
        self.client.post(update_url, {**data, "name": "Viool van opa", "size": ""})
        old.refresh_from_db()
        self.assertEqual(old.name, "Viool van opa")

    def test_create_needs_a_status_and_a_location_for_the_number(self):
        data = {
            "name": "V9",
            "category": self.violins.pk,
            "collection": self.collection.pk,
            "location_nr": 3,
        }
        response = self.client.post(self.url("create"), data)
        self.assertEqual(
            set(response.context["form"].errors), {"initial_status", "location"}
        )
        self.assertFalse(Asset.objects.filter(name="V9").exists())

    def test_create(self):
        response = self.client.get(self.url("create"))
        self.assertContains(response, 'name="initial_status"')
        self.assertContains(response, f'value="{date.today():%Y-%m-%d}"')
        data = {
            "name": "V9",
            "category": self.violins.pk,
            "collection": self.collection.pk,
            "initial_status": "issued_rent",
            "location": self.attic.pk,
        }
        response = self.client.post(self.url("create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("location", response.context["form"].errors)
        self.client.post(self.url("create"), {**data, "initial_status": "available"})
        asset = Asset.objects.get(name="V9")
        self.assertEqual(asset.current_status, "available")
        self.assertEqual(asset.status_changes.count(), 1)
        self.assertEqual(asset.location, self.attic)

    def test_future_purchase_date_does_not_block_later_statuses(self):
        self.client.post(
            self.url("create"),
            {
                "name": "V9",
                "category": self.violins.pk,
                "collection": self.collection.pk,
                "initial_status": "to_be_delivered",
                "start_date": date.today() + timedelta(days=7),
            },
        )
        asset = Asset.objects.get(name="V9")
        self.assertEqual(asset.status_changes.get().status_date, date.today())
        self._change_status(asset, new_status="available", location=self.attic.pk)
        asset = Asset.objects.get(pk=asset.pk)
        self.assertEqual(asset.current_status, "available")
        self.assertEqual(asset.location, self.attic)

    def _change_status(self, asset, **data):
        data.setdefault("status_date", date.today())
        return self.client.post(
            self.url("detail", asset.pk),
            {"action": "create_status_change", **data},
            follow=True,
        )

    def _get_messages(self, response):
        return [(m.level_tag, str(m)) for m in response.context["messages"]]

    def test_backdated_status_does_not_change_the_current_status(self):
        response = self._change_status(
            self.asset, new_status="under_review", status_date="2025-01-01"
        )
        self.assertEqual([m[0] for m in self._get_messages(response)], ["warning"])
        asset = Asset.objects.get(pk=self.asset.pk)
        self.assertEqual(asset.current_status, "available")
        self.assertEqual(asset.status_changes.count(), 2)

    def test_location_number_when_changing_status(self):
        cases = (
            ({"location": self.cupboard.pk}, self.cupboard, 4),
            ({"location_nr": 7}, self.cupboard, 7),
            ({"location": self.attic.pk}, self.attic, None),
            ({"location": self.attic.pk, "location_nr": 2}, self.attic, 2),
        )
        for data, location, number in cases:
            with self.subTest(data):
                self._change_status(self.asset, **data)
                self.asset.refresh_from_db()
                self.assertEqual(self.asset.location, location)
                self.assertEqual(self.asset.location_nr, number)

    def test_location_is_refused_for_the_current_status(self):
        rented = self.create_asset("V2", status="issued_rent")
        response = self._change_status(rented, location=self.attic.pk)
        self.assertEqual([m[0] for m in self._get_messages(response)], ["error"])
        self.assertEqual(rented.status_changes.count(), 1)

    def test_deleting_a_status_change_updates_the_location(self):
        rented = self.create_asset("V2", status="issued_rent")
        self._change_status(rented, new_status="available", location=self.attic.pk)
        change = rented.status_changes.last()
        self.client.post(
            self.url("detail", rented.pk),
            {"action": "delete_status_change", "status_change_id": change.pk},
        )
        rented = Asset.objects.get(pk=rented.pk)
        self.assertEqual(rented.current_status, "issued_rent")
        self.assertIsNone(rented.location)

    def test_asset_with_a_leftover_location_can_be_edited(self):
        rented = self.create_asset("V2", status="issued_rent")
        Asset.objects.filter(pk=rented.pk).update(location=self.attic)
        url = self.url("update", rented.pk)
        self.assertNotContains(self.client.get(url), 'name="location"')
        self.client.post(
            url,
            {
                "name": "V2A",
                "category": self.violins.pk,
                "collection": self.collection.pk,
            },
        )
        rented.refresh_from_db()
        self.assertEqual(rented.name, "V2A")
        self.assertIsNone(rented.location)

    def test_update_and_delete(self):
        url = self.url("update", self.asset.pk)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(
            url,
            {
                "name": "V1A",
                "category": self.violins.pk,
                "collection": self.collection.pk,
                "location": self.attic.pk,
            },
        )
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.name, "V1A")
        delete_url = self.url("delete", self.asset.pk)
        self.assertEqual(self.client.get(delete_url).status_code, 405)
        self.client.post(delete_url)
        self.assertFalse(Asset.objects.filter(pk=self.asset.pk).exists())


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PhotoTest(FrontendTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def _attach(self, asset, name="photo.jpg"):
        buffer = io.BytesIO()
        Image.new("RGB", (2000, 1000), "brown").save(buffer, "JPEG")
        return Attachment.objects.create(
            asset=asset, attachment=SimpleUploadedFile(name, buffer.getvalue())
        )

    def test_download_selection(self):
        asset = self.create_asset("V1")
        photos = [self._attach(asset), self._attach(asset)]
        url = self.url("attachment_download_zip", asset.pk)

        def download(ids):
            return self.client.post(
                url, {"attachment_ids": ids}, content_type="application/json"
            )

        response = download([photos[0].pk])
        content = b"".join(response.streaming_content)
        self.assertEqual(Image.open(io.BytesIO(content)).size, (2000, 1000))
        response = download([photo.pk for photo in photos])
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(len(archive.namelist()), 2)

    def test_first_image_is_the_photo_of_an_asset(self):
        asset = self.create_asset("V1")
        Attachment.objects.create(
            asset=asset, attachment=SimpleUploadedFile("invoice.pdf", b"pdf"), order=0
        )
        self.assertEqual(self.get_names({"warning": "no_photos"}), ["V1"])
        photo = self._attach(asset)
        self.assertEqual(asset.photos, [photo])
        self.assertContains(self.client.get(self.url("list")), photo.thumbnail_url)
        self.assertEqual(self.get_names({"warning": "no_photos"}), [])


class CustomerModeTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.asset = self.create_asset(
            "V1",
            listing_price=2500,
            purchase_value_asset=1111,
            location=self.cupboard,
        )
        Remark.objects.create(asset=self.asset, remark="Secret remark")
        self.create_asset("V2", status="issued_rent")
        self.client.post(self.url("customer_mode"))

    def test_pages_contain_no_internal_data(self):
        for url in (
            self.url("list"),
            self.url("detail", self.asset.pk),
            self.url("autocomplete") + "?q=V1",
        ):
            response = self.client.get(url)
            self.assertContains(response, "V1")
            for text in ("1111", "1.111", "Secret remark", "Moneybird"):
                self.assertNotContains(response, text)
            if url != self.url("list"):
                self.assertNotContains(response, "Cupboard")

    def test_only_available_assets(self):
        self.assertEqual(self.get_names(), ["V1"])
        self.assertEqual(self.get_names({"status": "issued_rent"}), ["V1"])
        self.assertEqual(self.get_names({"q": "secret"}), [])

    def test_internal_pages_redirect(self):
        names = "dashboard in_house photos locations workshop create list_selection"
        for name in names.split():
            self.assertRedirects(self.client.get(self.url(name)), self.url("list"))
        self.client.post(
            self.url("detail", self.asset.pk),
            {"action": "update_all", "listing_price": "1"},
        )
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.listing_price, 2500)

    def test_attachments_cannot_be_changed(self):
        attachment = Attachment.objects.create(
            asset=self.asset, attachment="inventory/attachments/photo.jpg"
        )
        args = [self.asset.pk, attachment.pk]
        for method, name in (("post", "delete"), ("get", "download")):
            response = getattr(self.client, method)(
                self.url(f"attachment_{name}", *args)
            )
            self.assertRedirects(response, self.url("list"))
        self.assertTrue(Attachment.objects.filter(pk=attachment.pk).exists())
        response = self.client.get(self.url("attachment_thumbnail", *args))
        self.assertRedirects(
            response, attachment.attachment.url, fetch_redirect_response=False
        )

    def test_leaving_customer_mode(self):
        self.client.post(self.url("customer_mode"))
        self.assertEqual(self.client.get(self.url("dashboard")).status_code, 200)


class OverviewPagesTest(FrontendTestCase):
    def test_dashboard(self):
        self.create_asset("V1", size=self.size, location=self.cupboard)
        self.create_asset("V2", status="sold")
        Ticket.objects.create(
            ticket_type=TicketType.objects.create(name="Repair"),
            description="Broken string",
            date_due=date(2026, 1, 1),
        )
        Ticket.objects.create(description="Without a type")
        response = self.client.get(self.url("dashboard"))
        self.assertContains(response, "Broken string")
        self.assertEqual(response.context["active_count"], 1)
        self.assertEqual(response.context["categories"][0]["count"], 1)
        self.assertEqual(response.context["locations"][0]["count"], 1)

    def test_recent_assets(self):
        created = self.create_asset("V1")
        changed = self.create_asset("V2")
        returned = self.create_asset("V3", status="issued_rent")
        long_ago = timezone.now() - timedelta(days=100)
        Asset.objects.update(created_at=long_ago, updated_at=long_ago)
        StatusChange.objects.update(created_at=long_ago)
        Asset.objects.filter(pk=created.pk).update(
            created_at=timezone.now(), updated_at=timezone.now()
        )
        changed.refresh_from_db()
        changed.listing_price = 5
        changed.save()
        returned.create_status_change(
            new_status="available", status_date=date.today(), comments="New strings"
        )
        response = self.client.get(self.url("dashboard"))
        recent = response.context["recent_assets"]
        self.assertEqual(
            [(item["asset"].name, item["kind"]) for item in recent],
            [("V3", "status"), ("V2", "changed"), ("V1", "created")],
        )
        self.assertContains(response, "New strings")

    def create_assets_in_house(self):
        self.create_asset("V10", size=self.size, location=self.cupboard, location_nr=3)
        self.create_asset("V9", size=self.size, status="under_review")
        self.create_asset("V8")
        self.create_asset("C1", category=self.cellos, status="maintenance_in_house")
        self.create_asset("V3", status="issued_rent")
        self.create_asset("V4", status="maintenance_external")

    def get_in_house(self, **params):
        response = self.client.get(self.url("in_house"), params)
        return response, [
            [asset.name for asset in group["assets"]]
            for group in response.context.get("groups", [])
        ]

    def test_in_house_starts_with_the_categories(self):
        self.create_assets_in_house()
        response, groups = self.get_in_house()
        self.assertEqual(groups, [])
        self.assertEqual(response.context["count"], 4)
        self.assertEqual(
            [(i["category"].name, i["count"]) for i in response.context["categories"]],
            [("Violins", 3), ("Cellos", 1)],
        )

    def test_bows_stand_next_to_their_instruments(self):
        Category.objects.all().delete()
        for name in ("Cellostok", "Dwarsfluit", "Viool", "Cello", "Vioolstok"):
            category = Category.objects.create(name=name, name_singular=name)
            self.create_asset(f"{name}-1", category=category)
        response = self.client.get(self.url("dashboard"))
        self.assertEqual(
            [
                (item["family"], item["category"].name)
                for item in response.context["categories"]
            ],
            [
                ("cello", "Cello"),
                ("cello", "Cellostok"),
                ("dwarsfluit", "Dwarsfluit"),
                ("viool", "Viool"),
                ("viool", "Vioolstok"),
            ],
        )
        self.assertContains(response, 'class="browse-family"', count=3)
        self.assertContains(response, 'class="browse-card"', count=5)
        response = self.client.get(self.url("list"))
        options = response.context["filter"].facets[0]["options"]
        self.assertEqual(
            [option["label"] for option in options],
            ["Cello", "Cellostok", "Dwarsfluit", "Viool", "Vioolstok"],
        )
        self.assertFalse([option for option in options if "depth" in option])
        cello = Category.objects.get(name="Cello")
        for name in ("list", "in_house"):
            response = self.client.get(self.url(name), {"category": cello.pk})
            self.assertContains(response, "Cello-1")
            self.assertNotContains(response, "Cellostok-1")

    def test_in_house_category_and_size(self):
        self.create_assets_in_house()
        response, groups = self.get_in_house(category=self.violins.pk)
        self.assertEqual(groups, [["V9", "V10"], ["V8"]])
        self.assertContains(response, "Shop › Cupboard #3")
        _response, groups = self.get_in_house(
            category=self.violins.pk, size=self.size.pk
        )
        self.assertEqual(groups, [["V9", "V10"]])
        for params in ({"category": "x"}, {"category": self.violins.pk, "size": "x"}):
            self.assertEqual(
                self.client.get(self.url("in_house"), params).status_code, 200
            )

    def test_in_house_search(self):
        self.create_assets_in_house()
        for query, names in (
            ("v1", ["V10"]),
            ("violin", ["V9", "V10", "V8"]),
            ("cupboard 4/4", ["V10"]),
            ("V3", []),
        ):
            _response, groups = self.get_in_house(q=query)
            self.assertEqual(groups, [names])
        with patch("inventory_frontend.views.in_house.MAX_SEARCH_RESULTS", 2):
            response, groups = self.get_in_house(q="violin")
        self.assertEqual(groups, [["V9", "V10"]])
        self.assertEqual(response.context["hidden_count"], 1)

    def test_dashboard_counts_the_same_locations_as_the_location_pages(self):
        self.create_asset("V1", location=self.cupboard)
        rented = self.create_asset("V2", status="issued_rent")
        Asset.objects.filter(pk=rented.pk).update(location=self.cupboard)
        response = self.client.get(self.url("dashboard"))
        counts = [item["count"] for item in response.context["locations"]]
        self.assertEqual(counts, [1])

    def test_dashboard_shows_what_is_in_a_group(self):
        self.create_asset("V1", location=self.cupboard)
        self.create_asset("V2", location=self.shop)
        self.create_asset("V3", status="issued_rent")
        self.create_asset("V4", status="issued_loan")
        response = self.client.get(self.url("dashboard"))

        def describe(name):
            return [
                (
                    str(group["item"].label if name == "statuses" else group["item"]),
                    group["count"],
                    [child["count"] for child in group["children"]],
                )
                for group in response.context[name]
            ]

        self.assertEqual(describe("locations"), [("Shop", 2, [1])])
        self.assertCountEqual(
            describe("statuses"), [("beschikbaar", 2, []), ("uitgegeven", 2, [1, 1])]
        )
        self.assertContains(response, "?status=issued_rent")

    def test_status_names_follow_the_status_types(self):
        StatusType.objects.filter(slug="under_review").update(name="Being inspected")
        asset = self.create_asset("V1", status="under_review")
        self.assertContains(
            self.client.get(self.url("workshop")), "Being inspected</option>"
        )
        self.assertContains(
            self.client.get(self.url("create")), "Being inspected</option>"
        )
        asset.create_status_change(new_status="issued_rent", status_date=date.today())
        self.assertContains(
            self.client.get(self.url("detail", asset.pk)), "Being inspected</option>"
        )

    @override_settings(MONEYBIRD_API_KEY=None, MONEYBIRD_ADMINISTRATION_ID=None)
    def test_financial_details_without_moneybird(self):
        asset = self.create_asset("V1", moneybird_asset_id=12)
        response = self.client.post(self.url("moneybird_panel", asset.pk))
        self.assertTrue(response.context["refresh_failed"])
        asset.refresh_from_db()
        self.assertEqual(asset.moneybird_asset_id, 12)

    @translation.override("en")
    def test_duration(self):
        for days, text in (
            (1, "1 day"),
            (59, "59 days"),
            (75, "2 months"),
            (800, "2 years"),
        ):
            self.assertEqual(format_duration(timedelta(days=days)), text)

    def test_pages_require_login(self):
        self.client.logout()
        names = "dashboard list in_house photos locations workshop create".split()
        for name in names:
            self.assertEqual(self.client.get(self.url(name)).status_code, 302)
        self.assertEqual(self.client.get(self.url("public_index")).status_code, 200)

    def test_index_redirects_to_the_dashboard(self):
        response = self.client.get(self.url("public_index"))
        self.assertRedirects(response, self.url("dashboard"))

    def test_workshop(self):
        asset = self.create_asset("V1", status="under_review")
        response = self.client.get(self.url("workshop"))
        self.assertContains(response, "V1")
        self.client.post(
            self.url("workshop_move"),
            {"asset": "V1", "status": "maintenance_external"},
        )
        asset = Asset.objects.get(pk=asset.pk)
        self.assertEqual(asset.current_status, "maintenance_external")
        self.assertContains(self.client.get(self.url("workshop")), "data-error=")
        response = self.client.post(
            self.url("workshop_move"), {"asset": "V1", "status": "sold"}
        )
        self.assertEqual(response.status_code, 400)


class LocationCheckTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.here = self.create_asset("V1", location=self.cupboard)
        self.missing = self.create_asset("V2", location=self.cupboard)
        self.elsewhere = self.create_asset("V3", location=self.attic)
        self.tag = ScanTag.objects.create(asset=self.here)
        self.scan_url = reverse("scan", args=[self.tag.pk])

    def test_a_location_is_not_inside_itself(self):
        for parent in (self.shop, self.cupboard):
            with self.subTest(parent):
                self.shop.parent = parent
                with self.assertRaises(ValidationError):
                    self.shop.full_clean()
        self.shop.parent = self.attic
        self.shop.full_clean()

    def test_location_pages(self):
        response = self.client.get(self.url("locations"))
        self.assertContains(response, "Cupboard")
        response = self.client.get(self.url("location_detail", self.shop.pk))
        self.assertEqual(
            [asset.name for asset in response.context["assets"]], ["V1", "V2"]
        )

    def test_only_the_first_assets_are_listed_during_a_stock_check(self):
        self.client.post(self.url("location_check_start", self.shop.pk))
        url = self.url("location_check", LocationCheck.objects.get().pk)
        with patch("inventory_frontend.views.locations.MAX_CHECK_ROWS", 1):
            response = self.client.get(url)
            self.assertContains(response, ">V1</a>")
            self.assertNotContains(response, ">V2</a>")
            self.assertEqual(response.context["expected_count"], 2)
            self.assertContains(self.client.get(url, {"all": 1}), ">V2</a>")
        response = self.client.post(f"{url}?all=1", {"action": "scan", "code": "V1"})
        self.assertRedirects(response, f"{url}?all=1")

    def test_scan_opens_the_asset(self):
        self.assertRedirects(
            self.client.get(self.scan_url), self.url("detail", self.here.pk)
        )

    def test_stock_check(self):
        self.client.post(self.url("location_check_start", self.shop.pk))
        check = LocationCheck.objects.get()
        url = self.url("location_check", check.pk)
        self.assertRedirects(self.client.get(self.scan_url), url)
        self.client.post(url, {"action": "scan", "code": "v3"})
        context = self.client.get(url).context
        self.assertEqual(context["found"], [self.here])
        self.assertEqual(context["missing"], [self.missing])
        self.assertEqual(context["unexpected"], [self.elsewhere])

        self.client.post(
            url, {"action": "move", "asset": "V3", "location": self.cupboard.pk}
        )
        self.elsewhere.refresh_from_db()
        self.assertEqual(self.elsewhere.location, self.cupboard)

        self.client.post(url, {"action": "finish"})
        self.assertRedirects(
            self.client.get(self.scan_url), self.url("detail", self.here.pk)
        )

    def test_scan_accepts_the_url_of_a_tag(self):
        self.client.post(self.url("location_check_start", self.shop.pk))
        check = LocationCheck.objects.get()
        self.client.post(
            self.url("location_check", check.pk),
            {"action": "scan", "code": f"https://example.com{self.scan_url}"},
        )
        self.assertEqual(check.scanned_assets.get(), self.here)

    def test_check_of_somebody_else_does_not_affect_scanning(self):
        other = get_user_model().objects.create_superuser(
            username="other", password="password"
        )
        LocationCheck.objects.create(location=self.shop, started_by=other)
        self.assertRedirects(
            self.client.get(self.scan_url), self.url("detail", self.here.pk)
        )

    def test_finished_check_keeps_its_result(self):
        self.client.post(self.url("location_check_start", self.shop.pk))
        url = self.url("location_check", LocationCheck.objects.get().pk)
        self.client.post(url, {"action": "scan", "code": "V1"})
        self.client.post(url, {"action": "scan", "code": "V3"})
        self.client.post(url, {"action": "finish"})
        for asset in (self.here, self.missing):
            asset.create_status_change(new_status="sold", status_date=date(2026, 6, 1))
        context = self.client.get(url).context
        self.assertEqual(context["found"], [self.here])
        self.assertEqual(context["missing"], [self.missing])
        self.assertEqual(context["unexpected"], [self.elsewhere])

    def test_undo_scan(self):
        self.client.post(self.url("location_check_start", self.shop.pk))
        check = LocationCheck.objects.get()
        url = self.url("location_check", check.pk)
        self.client.post(url, {"action": "scan", "code": "V1"})
        self.client.post(url, {"action": "unscan", "asset": "V1"})
        self.assertFalse(check.scanned_assets.exists())

    def test_old_check_is_not_resumed(self):
        old = LocationCheck.objects.create(
            location=self.shop,
            started_by=self.user,
            last_scan_at=timezone.now() - timedelta(days=200),
        )
        old.scanned_assets.add(self.here)
        self.client.post(self.url("location_check_start", self.shop.pk))
        check = LocationCheck.objects.latest("pk")
        self.assertNotEqual(check, old)
        self.assertFalse(check.scanned_assets.exists())
        self.client.post(self.url("location_check_start", self.shop.pk))
        self.assertEqual(LocationCheck.objects.count(), 2)

    def test_scans_are_added_to_the_check_that_was_opened_last(self):
        first, second = (
            LocationCheck.objects.create(location=location, started_by=self.user)
            for location in (self.shop, self.attic)
        )
        LocationCheck.objects.update(last_scan_at=timezone.now() - timedelta(hours=2))
        self.client.get(self.url("location_check", second.pk))
        self.client.get(self.url("location_check", first.pk))
        self.client.get(self.scan_url)
        self.assertEqual(first.scanned_assets.get(), self.here)
        self.assertFalse(second.scanned_assets.exists())

    def test_clear_stale_locations(self):
        Asset.objects.filter(pk=self.here.pk).update(local_status="sold")
        StatusChange.objects.filter(asset=self.here).update(new_status="sold")
        call_command("clearstalelocations", dry_run=True, stdout=io.StringIO())
        self.here.refresh_from_db()
        self.assertEqual(self.here.location, self.cupboard)
        call_command("clearstalelocations", stdout=io.StringIO())
        self.here.refresh_from_db()
        self.missing.refresh_from_db()
        self.assertIsNone(self.here.location)
        self.assertEqual(self.missing.location, self.cupboard)
