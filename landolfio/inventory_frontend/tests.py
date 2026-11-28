import json
import shutil
import tempfile
import uuid
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django_drf_filepond.models import StoredUpload, TemporaryUpload

from inventory.models.asset import Asset
from inventory.models.attachment import Attachment
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.models.location import Location

MEDIA_ROOT = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class AttachmentViewsTest(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.category = Category.objects.create(name="Cellos", name_singular="Cello")
        self.collection = Collection.objects.create(name="Default")
        self.asset = Asset.objects.create(
            id=uuid.UUID("10d4ad64-3f54-42f1-8e85-b6ff25e8b7b3"),
            name="C44385",
            category=self.category,
            collection=self.collection,
        )
        self.staff = get_user_model().objects.create_user(
            username="staff", password="pw", is_staff=True
        )
        self.staff.user_permissions.add(
            *Permission.objects.filter(content_type__app_label="inventory")
        )
        self.superuser = get_user_model().objects.create_superuser(
            username="admin", password="pw"
        )

    def _create_attachment(self, order=0):
        return Attachment.objects.create(
            asset=self.asset,
            order=order,
            attachment=SimpleUploadedFile("photo.jpg", b"data"),
        )

    def test_detail_renders_correct_delete_url(self):
        attachment = self._create_attachment()
        self.client.force_login(self.staff)
        response = self.client.get(
            reverse("inventory_frontend:detail", args=[self.asset.pk])
        )
        self.assertContains(
            response,
            reverse(
                "inventory_frontend:attachment_delete",
                args=[self.asset.pk, attachment.pk],
            ),
        )
        self.assertContains(
            response,
            reverse(
                "inventory_frontend:attachment_download",
                args=[self.asset.pk, attachment.pk],
            ),
        )
        self.assertNotContains(response, ".replace('0'")

    def test_delete_attachment(self):
        for user in [self.staff, self.superuser]:
            with self.subTest(user=user.username):
                attachment = self._create_attachment()
                self.client.force_login(user)
                response = self.client.post(
                    reverse(
                        "inventory_frontend:attachment_delete",
                        args=[self.asset.pk, attachment.pk],
                    )
                )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["success"])
                self.assertFalse(Attachment.objects.filter(pk=attachment.pk).exists())

    def test_reorder_attachments_constant_queries(self):
        self.client.force_login(self.staff)
        url = reverse("inventory_frontend:attachment_reorder", args=[self.asset.pk])

        def reorder(ids):
            with CaptureQueriesContext(connection) as ctx:
                response = self.client.post(
                    url,
                    json.dumps({"attachment_ids": ids}),
                    content_type="application/json",
                )
            self.assertTrue(response.json()["success"])
            return len(ctx.captured_queries)

        attachments = [self._create_attachment(order=i) for i in range(2)]
        few = reorder([a.pk for a in reversed(attachments)])
        attachments += [self._create_attachment(order=i) for i in range(2, 6)]
        ids = [a.pk for a in reversed(attachments)]
        many = reorder(ids)
        self.assertEqual(few, many)
        self.assertEqual(list(self.asset.attachments.values_list("pk", flat=True)), ids)

    def test_detail_location_queries_constant(self):
        self.client.force_login(self.staff)
        url = reverse("inventory_frontend:detail", args=[self.asset.pk])

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(url)
            return len(ctx.captured_queries)

        root = Location.objects.create(name="Root")
        Location.objects.create(name="Child", parent=root)
        few = count()
        parent = root
        for i in range(5):
            parent = Location.objects.create(name=f"Level {i}", parent=parent)
        self.assertEqual(few, count())

    def test_upload_already_stored_does_not_crash(self):
        upload_id = "NRhSfoz7oZR562cUG7od3d"
        tu = TemporaryUpload.objects.create(
            upload_id=upload_id,
            file_id="a" * 22,
            file=f"{upload_id}/photo.jpg",
            upload_name="photo.jpg",
            upload_type=TemporaryUpload.FILE_DATA,
        )
        StoredUpload.objects.create(
            upload_id=upload_id,
            file="inventory/attachments/stored-photo.jpg",
            uploaded=tu.uploaded,
        )
        self.client.force_login(self.staff)
        url = reverse("inventory_frontend:detail", args=[self.asset.pk])

        self.client.post(url, {"filepond": upload_id})
        self.assertFalse(TemporaryUpload.objects.filter(upload_id=upload_id).exists())
        self.assertEqual(
            list(self.asset.attachments.values_list("attachment", flat=True)),
            ["inventory/attachments/stored-photo.jpg"],
        )

        TemporaryUpload.objects.create(
            upload_id=upload_id,
            file_id="a" * 22,
            file=f"{upload_id}/photo.jpg",
            upload_name="photo.jpg",
            upload_type=TemporaryUpload.FILE_DATA,
        )
        self.client.post(url, {"filepond": upload_id})
        self.assertEqual(self.asset.attachments.count(), 1)
