from types import SimpleNamespace

from django.test import SimpleTestCase

from inventory.models.attachment import attachments_directory_path


class AttachmentDirectoryPathTest(SimpleTestCase):
    def setUp(self):
        self.instance = SimpleNamespace(asset=SimpleNamespace(id="abc", name="C412"))

    def test_single_extension(self):
        path = attachments_directory_path(self.instance, "photo.jpg")
        self.assertRegex(path, r"^inventory/attachments/abc/C412-photo-\w{8}\.jpg$")

    def test_multiple_dots(self):
        path = attachments_directory_path(self.instance, "IMG.2026.11.28.jpeg")
        self.assertRegex(
            path, r"^inventory/attachments/abc/C412-IMG\.2026\.11\.28-\w{8}\.jpeg$"
        )

    def test_no_extension(self):
        path = attachments_directory_path(self.instance, "photo")
        self.assertRegex(path, r"^inventory/attachments/abc/C412-photo-\w{8}$")
