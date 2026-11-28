import shutil
import tempfile
import uuid
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.db import IntegrityError
from django.test import RequestFactory, TestCase, override_settings
from django_drf_filepond.models import StoredUpload, TemporaryUpload

from inventory.admin_views import ViewAssetView
from inventory.models.asset import Asset
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.services import store_filepond_attachment

MEDIA_ROOT = tempfile.mkdtemp()
UPLOAD_ID = "NRhSfoz7oZR562cUG7od3d"
STORED_FILE = "inventory/attachments/stored-photo.jpg"


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class FilepondUploadTest(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.asset = Asset.objects.create(
            id=uuid.UUID("10d4ad64-3f54-42f1-8e85-b6ff25e8b7b3"),
            name="C44385",
            category=Category.objects.create(name="Cellos", name_singular="Cello"),
            collection=Collection.objects.create(name="Default"),
        )
        self.staff = get_user_model().objects.create_user(
            username="staff", password="pw", is_staff=True
        )

    def _temporary_upload(self):
        return TemporaryUpload.objects.create(
            upload_id=UPLOAD_ID,
            file_id="a" * 22,
            file=f"{UPLOAD_ID}/photo.jpg",
            upload_name="photo.jpg",
            upload_type=TemporaryUpload.FILE_DATA,
        )

    def _stored_upload(self, tu):
        return StoredUpload.objects.create(
            upload_id=UPLOAD_ID, file=STORED_FILE, uploaded=tu.uploaded
        )

    def _admin_post(self):
        request = RequestFactory().post("/", {"filepond": UPLOAD_ID})
        request.user = self.staff
        request.session = {}
        request._messages = FallbackStorage(request)
        return ViewAssetView.as_view()(request, id=self.asset.pk)

    def test_admin_upload_already_stored_does_not_crash(self):
        self._stored_upload(self._temporary_upload())

        response = self._admin_post()
        self.assertEqual(response.status_code, 302)
        self.assertFalse(TemporaryUpload.objects.filter(upload_id=UPLOAD_ID).exists())
        self.assertEqual(
            list(self.asset.attachments.values_list("attachment", flat=True)),
            [STORED_FILE],
        )

        self._temporary_upload()
        self._admin_post()
        self.assertEqual(self.asset.attachments.count(), 1)

    def test_admin_upload_missing_temporary_upload(self):
        response = self._admin_post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.asset.attachments.count(), 0)

    def test_integrity_error_falls_back_to_existing_stored_upload(self):
        tu = self._temporary_upload()
        self._stored_upload(tu)
        real_filter = StoredUpload.objects.filter
        with (
            mock.patch.object(
                StoredUpload.objects,
                "filter",
                side_effect=[
                    StoredUpload.objects.none(),
                    real_filter(upload_id=UPLOAD_ID),
                ],
            ),
            mock.patch(
                "inventory.services.store_upload", side_effect=IntegrityError
            ) as store,
        ):
            attachment = store_filepond_attachment(self.asset, tu)

        store.assert_called_once()
        self.assertEqual(attachment.attachment.name, STORED_FILE)
        self.assertEqual(attachment.order, 1)
        self.assertFalse(TemporaryUpload.objects.filter(upload_id=UPLOAD_ID).exists())

    def test_integrity_error_does_not_duplicate_attachment(self):
        tu = self._temporary_upload()
        self._stored_upload(tu)
        store_filepond_attachment(self.asset, tu)
        tu = self._temporary_upload()
        real_filter = StoredUpload.objects.filter
        with (
            mock.patch.object(
                StoredUpload.objects,
                "filter",
                side_effect=[
                    StoredUpload.objects.none(),
                    real_filter(upload_id=UPLOAD_ID),
                ],
            ),
            mock.patch("inventory.services.store_upload", side_effect=IntegrityError),
        ):
            self.assertIsNone(store_filepond_attachment(self.asset, tu))
        self.assertEqual(self.asset.attachments.count(), 1)

    def test_integrity_error_without_stored_upload_is_raised(self):
        tu = self._temporary_upload()
        with mock.patch("inventory.services.store_upload", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                store_filepond_attachment(self.asset, tu)
        self.assertEqual(self.asset.attachments.count(), 0)
