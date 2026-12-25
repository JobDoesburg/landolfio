import shutil
import tempfile
from io import BytesIO, StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from inventory.models.asset import Asset
from inventory.models.attachment import Attachment
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.tasks import create_attachment_thumbnail
from inventory.thumbnails import create_thumbnail, render_thumbnail

MEDIA_ROOT = tempfile.mkdtemp()


def image_bytes(size=(1200, 900), image_format="JPEG", mode="RGB", orientation=None):
    output = BytesIO()
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    Image.new(mode, size, "red" if mode != "P" else 1).save(
        output, image_format, exif=exif
    )
    return output.getvalue()


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ThumbnailTest(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.asset = Asset.objects.create(
            name="C44385",
            category=Category.objects.create(name="Cellos", name_singular="Cello"),
            collection=Collection.objects.create(name="Default"),
        )
        self.user = get_user_model().objects.create_user(username="user", password="pw")

    def _attachment(self, name="photo é 1.jpg", content=None):
        return Attachment.objects.create(
            asset=self.asset,
            attachment=SimpleUploadedFile(
                name, image_bytes() if content is None else content
            ),
        )

    def _url(self, attachment):
        return reverse(
            "inventory_frontend:attachment_thumbnail",
            args=[self.asset.pk, attachment.pk],
        )

    def test_render_formats(self):
        cases = {
            "jpeg": (image_bytes(), (600, 450)),
            "rotated": (image_bytes(orientation=6), (450, 600)),
            "cmyk": (image_bytes(mode="CMYK"), (600, 450)),
            "palette png": (image_bytes(image_format="PNG", mode="P"), (600, 450)),
            "transparent png": (
                image_bytes(image_format="PNG", mode="RGBA"),
                (600, 450),
            ),
            "tiff": (image_bytes(image_format="TIFF"), (600, 450)),
            "small": (image_bytes(size=(100, 50)), (100, 50)),
        }
        for label, (content, size) in cases.items():
            with self.subTest(label):
                with Image.open(BytesIO(render_thumbnail(BytesIO(content)))) as image:
                    self.assertEqual(image.format, "WEBP")
                    self.assertEqual(image.size, size)

    def test_upload_enqueues_and_task_creates_thumbnail(self):
        with mock.patch.object(type(create_attachment_thumbnail), "enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                attachment = self._attachment()
            enqueue.assert_called_once_with(attachment.pk)
        create_attachment_thumbnail.func(attachment.pk)
        attachment.refresh_from_db()
        self.assertTrue(attachment.thumbnail.storage.exists(attachment.thumbnail.name))
        with mock.patch.object(type(create_attachment_thumbnail), "enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                attachment.save()
                self._attachment("manual.pdf", b"pdf")
            enqueue.assert_not_called()

    def test_task_ignores_deleted_attachment(self):
        create_attachment_thumbnail.func(0)

    def test_corrupt_and_missing_files_are_skipped(self):
        corrupt = self._attachment(content=b"not an image")
        missing = Attachment.objects.create(asset=self.asset, attachment="missing.jpg")
        with self.assertLogs("inventory.thumbnails", "WARNING"):
            self.assertFalse(create_thumbnail(corrupt))
            self.assertFalse(create_thumbnail(missing))
        self.assertFalse(Attachment.objects.exclude(thumbnail="").exists())

    def test_view_serves_cacheable_thumbnail(self):
        attachment = self._attachment()
        create_thumbnail(attachment)
        self.client.force_login(self.user)
        response = self.client.get(self._url(attachment))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/webp")
        self.assertIn("private", response["Cache-Control"])
        self.assertIn("immutable", response["Cache-Control"])

    def test_view_falls_back_to_original_without_caching(self):
        attachment = self._attachment()
        self.client.force_login(self.user)
        response = self.client.get(self._url(attachment))
        self.assertRedirects(
            response, attachment.attachment.url, fetch_redirect_response=False
        )
        self.assertIn("no-store", response["Cache-Control"])
        create_thumbnail(attachment)
        attachment.thumbnail.storage.delete(attachment.thumbnail.name)
        self.assertEqual(self.client.get(self._url(attachment)).status_code, 302)

    def test_view_requires_login_and_matching_asset(self):
        attachment = self._attachment()
        create_thumbnail(attachment)
        response = self.client.get(self._url(attachment))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
        self.client.force_login(self.user)
        other = reverse(
            "inventory_frontend:attachment_thumbnail",
            args=["10d4ad64-3f54-42f1-8e85-b6ff25e8b7b3", attachment.pk],
        )
        self.assertEqual(self.client.get(other).status_code, 404)

    def test_pages_use_thumbnails(self):
        attachment = self._attachment()
        document = self._attachment("manual.pdf", b"pdf")
        self.assertIn("page.jpg", document.thumbnail_url)
        self.user.is_superuser = self.user.is_staff = True
        self.user.save()
        self.client.force_login(self.user)
        detail = self.client.get(
            reverse("inventory_frontend:detail", args=[self.asset.pk])
        )
        self.assertContains(detail, f'<img src="{attachment.thumbnail_url}"')
        self.assertContains(detail, "thumb: image.src")
        self.assertContains(
            detail, f'data-attachment-url="{attachment.attachment.url}"'
        )
        overview = self.client.get(reverse("inventory_frontend:list"))
        self.assertContains(overview, attachment.thumbnail_url)
        self.assertNotContains(overview, attachment.attachment.url)

    def test_delete_and_replace_remove_thumbnail(self):
        attachment = self._attachment()
        create_thumbnail(attachment)
        storage, first = attachment.thumbnail.storage, attachment.thumbnail.name
        attachment = Attachment.objects.get(pk=attachment.pk)
        attachment.attachment = SimpleUploadedFile("other.jpg", image_bytes())
        attachment.save()
        attachment.refresh_from_db()
        self.assertEqual(attachment.thumbnail.name, "")
        self.assertFalse(storage.exists(first))
        create_thumbnail(attachment)
        second = attachment.thumbnail.name
        self.assertNotEqual(first, second)
        attachment.delete()
        self.assertFalse(storage.exists(second))

    def test_command_creates_missing_and_reuses_existing(self):
        attachments = [self._attachment() for _ in range(3)]
        self._attachment("manual.pdf", b"pdf")
        call_command("createthumbnails", limit=1, stdout=StringIO())
        self.assertEqual(Attachment.objects.exclude(thumbnail="").count(), 1)
        output = StringIO()
        call_command("createthumbnails", stdout=output)
        self.assertIn("2 of 2", output.getvalue())

        names = set(Attachment.objects.values_list("thumbnail", flat=True))
        Attachment.objects.update(thumbnail="")
        with mock.patch("inventory.thumbnails.render_thumbnail") as render:
            call_command("createthumbnails", stdout=StringIO())
        render.assert_not_called()
        self.assertEqual(
            names, set(Attachment.objects.values_list("thumbnail", flat=True))
        )
        self.assertEqual(len(names), len(attachments) + 1)
