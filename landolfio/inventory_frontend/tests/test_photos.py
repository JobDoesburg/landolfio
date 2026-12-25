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
        return (
            [asset.name for asset in context["returned"]],
            [asset.name for asset in context["without_photos"]],
        )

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
        self.assertEqual(self._get_todo(), ([], ["V1"]))
        returned.create_status_change(
            new_status="under_review", status_date=date.today()
        )
        returned.create_status_change(new_status="available", status_date=date.today())
        self.assertEqual(self._get_todo(), (["V3"], ["V1"]))
        self.assertEqual(
            self.client.get(self.url("dashboard")).context["photo_count"], 2
        )
        detail_url = self.url("detail", returned.pk)
        self.assertTrue(self.client.get(detail_url).context["needs_photos"])
        Attachment.objects.create(asset=returned, attachment="new.jpg")
        self.assertEqual(self._get_todo(), ([], ["V1"]))
        self.assertFalse(self.client.get(detail_url).context["needs_photos"])

    def test_long_ago_returned_assets_are_not_listed(self):
        returned = self.create_asset("V3", status="issued_rent")
        Attachment.objects.create(asset=returned, attachment="old.jpg")
        Attachment.objects.update(upload_date=date(2026, 1, 1))
        returned.create_status_change(
            new_status="available", status_date=date.today() - timedelta(days=31)
        )
        self.assertEqual(self._get_todo(), ([], ["V1"]))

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
