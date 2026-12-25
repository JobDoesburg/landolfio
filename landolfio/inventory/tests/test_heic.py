import os
import shutil
import tempfile
from io import BytesIO
from unittest import mock

from django.test import TestCase
from django_drf_filepond.models import TemporaryUpload
from PIL import Image

from inventory.heic import convert_heic_upload, heic_to_jpeg
from inventory.models.asset import Asset
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.services import store_filepond_attachment

UPLOAD_ID = "b" * 22


def heic_bytes():
    exif = Image.Exif()
    exif[0x0110] = "iPhone"
    exif[0x0112] = 6
    output = BytesIO()
    Image.new("RGB", (400, 300), "red").save(
        output, "HEIF", exif=exif, icc_profile=b"profile"
    )
    return output.getvalue()


class HeicTest(TestCase):
    def setUp(self):
        self.asset = Asset.objects.create(
            name="C44385",
            category=Category.objects.create(name="Cellos", name_singular="Cello"),
            collection=Collection.objects.create(name="Default"),
        )
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        patcher = mock.patch.object(
            TemporaryUpload,
            "get_file_path",
            lambda upload: os.path.join(directory, upload.upload_name),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _upload(self, name, content):
        upload = TemporaryUpload(
            upload_id=UPLOAD_ID,
            file_id="a" * 22,
            file=f"{UPLOAD_ID}/{name}",
            upload_name=name,
            upload_type=TemporaryUpload.FILE_DATA,
        )
        with open(upload.get_file_path(), "wb") as file:
            file.write(content)
        return upload

    def _content(self, upload):
        with open(upload.get_file_path(), "rb") as file:
            return file.read()

    def test_conversion_keeps_metadata_without_rotating_twice(self):
        with Image.open(BytesIO(heic_to_jpeg(BytesIO(heic_bytes())))) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (400, 300))
            self.assertEqual(image.getexif().get(0x0112, 1), 1)
            self.assertEqual(image.getexif()[0x0110], "iPhone")
            self.assertEqual(image.info["icc_profile"], b"profile")

    def test_heic_upload_becomes_jpeg(self):
        upload = self._upload("IMG_7277.HEIC", heic_bytes())
        self.assertEqual(convert_heic_upload(upload), "IMG_7277.jpg")
        self.assertTrue(self._content(upload).startswith(b"\xff\xd8"))

    def test_other_and_broken_uploads_are_untouched(self):
        for name, content in (("a.jpg", b"jpeg"), ("b.heic", b"broken")):
            with self.subTest(name=name):
                upload = self._upload(name, content)
                self.assertEqual(convert_heic_upload(upload), name)
                self.assertEqual(self._content(upload), content)

    def test_attachment_is_stored_with_converted_name(self):
        upload = self._upload("IMG_7277.HEIC", heic_bytes())
        upload.save()
        with mock.patch(
            "inventory.services.store_upload", side_effect=RuntimeError
        ) as store:
            with self.assertRaises(RuntimeError):
                store_filepond_attachment(self.asset, upload)
        path = store.call_args.args[1]
        self.assertIn("IMG_7277-", path)
        self.assertTrue(path.endswith(".jpg"))
