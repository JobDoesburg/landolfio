import shutil
import tempfile
from datetime import date, timedelta
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from inventory.models.asset import Asset
from inventory.models.attachment import Attachment
from inventory_frontend.tests.base import FrontendTestCase
from scantags.models import ScanTag

MEDIA_ROOT = tempfile.mkdtemp()
HTMX = {"HTTP_HX_REQUEST": "true"}


def image_file(name="photo.jpg", image_format="JPEG", size=(400, 300)):
    output = BytesIO()
    Image.new("RGB", size, "brown").save(output, image_format)
    return SimpleUploadedFile(name, output.getvalue())


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PhotoFlowTest(FrontendTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.asset = self.create_asset("V1")
        self.session_url = self.url("photo_session", self.asset.pk)

    def _upload(self, file):
        return self.client.post(self.session_url, {"photo": file})

    def _get_todo(self):
        context = self.client.get(self.url("photos")).context
        return tuple(
            [asset.name for asset in context[name]]
            for name in ("to_check", "needing_photos", "without_photos")
        )

    def _create_returned_asset(self, name="V3", days=0):
        returned = self.create_asset(name, status="issued_rent")
        old = Attachment.objects.create(asset=returned, attachment="old.jpg", order=1)
        Attachment.objects.filter(pk=old.pk).update(
            upload_date=date(2026, 1, 1), created_at=None
        )
        returned.create_status_change(
            new_status="available", status_date=date.today() - timedelta(days=days)
        )
        return returned

    def _review(self, asset, decision, **headers):
        return self.client.post(
            self.url("photo_review", asset.pk), {"decision": decision}, **headers
        )

    def _get_photo_names(self, asset):
        return [
            "old" if photo.attachment.name == "old.jpg" else photo.filename[3:6]
            for photo in asset.attachments.all()
        ]

    def test_upload_and_delete(self):
        Attachment.objects.create(asset=self.asset, attachment="old.jpg", order=3)
        old = Asset.objects.get(pk=self.asset.pk).updated_at
        response = self._upload(image_file("foto.jpg"))
        self.assertEqual(response.status_code, 201)
        photo = self.asset.attachments.last()
        self.assertEqual(photo.order, 4)
        self.assertIn("V1-foto-", photo.filename)
        self.assertGreater(Asset.objects.get(pk=self.asset.pk).updated_at, old)
        self.assertContains(self.client.get(self.session_url), photo.thumbnail_url)
        self.client.post(response.json()["delete_url"])
        self.assertEqual(self.asset.attachments.count(), 1)
        self.assertFalse(list(self.client.get(self.session_url).context["messages"]))

    def test_heic_becomes_jpeg(self):
        self.assertEqual(self._upload(image_file("a.heic", "HEIF")).status_code, 201)
        photo = self.asset.attachments.get()
        self.assertTrue(photo.filename.endswith(".jpg"))
        with photo.attachment.open() as file, Image.open(file) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (400, 300))

    def test_only_photos_are_accepted(self):
        for file in (SimpleUploadedFile("a.jpg", b"<script>"), ""):
            response = self._upload(file)
            self.assertEqual(response.status_code, 400)
            self.assertIn("error", response.json())
        self.assertFalse(self.asset.attachments.exists())

    def test_extension_follows_the_content(self):
        self._upload(image_file("page.html", "PNG"))
        self.assertTrue(self.asset.attachments.get().filename.endswith(".png"))

    def test_todo(self):
        self.create_asset("V2", status="issued_rent")
        returned = self.create_asset("V3", status="issued_rent")
        Attachment.objects.create(asset=returned, attachment="old.jpg")
        Attachment.objects.update(upload_date=date(2026, 1, 1))
        self.assertEqual(self._get_todo(), ([], [], ["V1"]))
        returned.create_status_change(
            new_status="under_review", status_date=date.today()
        )
        returned.create_status_change(new_status="available", status_date=date.today())
        self.assertEqual(self._get_todo(), (["V3"], [], ["V1"]))
        context = self.client.get(self.url("dashboard")).context
        self.assertEqual((context["photo_check_count"], context["photo_count"]), (1, 1))
        context = self.client.get(self.url("detail", returned.pk)).context
        self.assertEqual(context["photos_to_check"], returned)
        self.assertFalse(context["needs_photos"])
        Attachment.objects.create(asset=returned, attachment="new.jpg")
        self.assertEqual(self._get_todo(), ([], [], ["V1"]))
        context = self.client.get(self.url("detail", returned.pk)).context
        self.assertIsNone(context["photos_to_check"])

    def test_returned_assets_stay_listed_until_checked(self):
        returned = self._create_returned_asset(days=300)
        self.assertEqual(self._get_todo(), (["V3"], [], ["V1"]))
        self.assertContains(
            self.client.get(self.url("photo_session", returned.pk)), 'value="good"'
        )
        response = self._review(returned, "good")
        self.assertRedirects(response, self.url("detail", returned.pk))
        self.assertEqual(self._get_todo(), ([], [], ["V1"]))
        returned.create_status_change(
            new_status="issued_rent", status_date=date.today() + timedelta(days=5)
        )
        returned.create_status_change(
            new_status="available", status_date=date.today() + timedelta(days=9)
        )
        self.assertEqual(self._get_todo(), (["V3"], [], ["V1"]))

    def test_returned_assets_without_photos_only_need_photos(self):
        self._create_returned_asset().attachments.all().delete()
        self.assertEqual(self._get_todo(), ([], [], ["V3", "V1"]))

    def test_check_from_the_list(self):
        returned = self._create_returned_asset()
        response = self._review(returned, "good", **HTMX)
        self.assertContains(response, "undo")
        self.assertContains(response, 'hx-swap-oob="true">0<')
        response = self._review(returned, "undo", **HTMX)
        self.assertContains(response, 'hx-swap-oob="true">1<')
        self.assertContains(response, "photo-check-photos")
        self.assertEqual(self._get_todo(), (["V3"], [], ["V1"]))
        response = self._review(returned, "new", **HTMX)
        self.assertContains(response, self.url("photo_session", returned.pk))
        self.assertEqual(self._get_todo(), ([], ["V3"], ["V1"]))
        self._review(returned, "undo", **HTMX)
        self.assertEqual(self._get_todo(), (["V3"], [], ["V1"]))
        self._review(returned, "wrong", **HTMX)
        self.assertEqual(self._get_todo(), (["V3"], [], ["V1"]))

    def test_new_photos_come_before_the_old_ones(self):
        returned = self._create_returned_asset()
        url = self.url("photo_session", returned.pk)
        for name in ("aaa", "bbb"):
            self.client.post(url, {"photo": image_file(f"{name}.jpg")})
        self.assertEqual(self._get_photo_names(returned), ["aaa", "bbb", "old"])
        self.assertEqual(self._get_todo(), ([], [], ["V1"]))
        for photo in returned.attachments.exclude(attachment="old.jpg"):
            photo.delete()
        self.assertEqual(self._get_todo(), ([], ["V3"], ["V1"]))

    def test_order_does_not_change_if_the_photos_are_still_good(self):
        returned = self._create_returned_asset()
        self._review(returned, "good")
        self.client.post(
            self.url("photo_session", returned.pk), {"photo": image_file("aaa.jpg")}
        )
        self.assertEqual(self._get_photo_names(returned), ["old", "aaa"])

    def test_other_files_are_not_new_photos(self):
        returned = self._create_returned_asset()
        response = self.client.post(
            self.url("photo_session", returned.pk),
            {"photo": SimpleUploadedFile("a.jpg", b"no photo")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._get_todo(), (["V3"], [], ["V1"]))

    def test_tick_that_new_photos_are_needed(self):
        rented = self.create_asset("V2", status="issued_rent")
        Attachment.objects.create(asset=rented, attachment="old.jpg")
        detail_url = self.url("detail", rented.pk)
        self._review(rented, "new")
        context = self.client.get(detail_url).context
        self.assertTrue(context["needs_new_photos"])
        self.assertFalse(context["needs_photos"])
        self.assertEqual(self._get_todo(), ([], [], ["V1"]))
        self.assertEqual(self.get_names({"warning": "new_photos"}), ["V2"])
        rented.create_status_change(new_status="available", status_date=date.today())
        self.assertEqual(self._get_todo(), ([], ["V2"], ["V1"]))
        self.assertTrue(self.client.get(detail_url).context["needs_photos"])
        self._review(rented, "not_needed")
        self.assertEqual(self.get_names({"warning": "new_photos"}), [])

    def test_asset_without_photos_is_listed_once(self):
        asset = Asset.objects.get(name="V1")
        self.assertEqual(self._get_todo(), ([], [], ["V1"]))
        self._review(asset, "new")
        self.assertEqual(self._get_todo(), ([], ["V1"], []))
        self.assertEqual(self.get_names({"warning": "no_photos"}), ["V1"])
        Attachment.objects.create(asset=asset, attachment="manual.pdf")
        self.assertEqual(self.get_names({"warning": "no_photos"}), ["V1"])
        Attachment.objects.create(asset=asset, attachment="photo.jpg")
        self.assertEqual(self.get_names({"warning": "no_photos"}), [])
        self.assertEqual(self._get_todo(), ([], [], []))

    def test_choose_when_taking_back(self):
        for photos, expected in (
            ("good", ([], [], ["V1"])),
            ("new", ([], ["V2"], ["V1"])),
            ("", (["V2"], [], ["V1"])),
        ):
            with self.subTest(photos):
                Asset.objects.filter(name="V2").delete()
                rented = self.create_asset("V2", status="issued_rent")
                Attachment.objects.create(asset=rented, attachment="old.jpg")
                Attachment.objects.update(upload_date=date(2026, 1, 1))
                url = self.url("detail", rented.pk)
                self.assertContains(self.client.get(url), 'name="photos"')
                self.client.post(
                    url,
                    {
                        "action": "create_status_change",
                        "new_status": "available",
                        "status_date": "2026-12-01",
                        "photos": photos,
                    },
                )
                self.assertEqual(self._get_todo(), expected)

    def test_scan(self):
        tag = ScanTag.objects.create(asset=self.asset)
        url = self.url("photos")
        for code in (f"https://example.com/scan/{tag.pk}/", tag.pk, "v1"):
            with self.subTest(code):
                response = self.client.get(url, {"code": code})
                self.assertRedirects(response, self.session_url)
                response = self.client.get(url, {"code": code}, **HTMX)
                self.assertIn(self.session_url, response["HX-Location"])
        response = self.client.get(url, {"code": "https://example.com/x/ABC"}, **HTMX)
        self.assertContains(response, "“ABC”")
        self.assertNotContains(response, "<html")

    def test_create_and_take_photos(self):
        response = self.client.post(
            self.url("create"),
            {
                "name": "V9",
                "category": self.violins.pk,
                "collection": self.collection.pk,
                "initial_status": "available",
                "take_photos": "1",
            },
        )
        asset = Asset.objects.get(name="V9")
        self.assertRedirects(response, self.url("photo_session", asset.pk))
