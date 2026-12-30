import base64
import tempfile
from datetime import date
from io import BytesIO
from unittest import mock

from django.core.files.base import ContentFile
from django.test import override_settings
from PIL import Image

from inventory.models.attachment import Attachment
from mcp_server.tests.test_mcp import McpTestCase
from moneybird.administration import Administration


class PhotosTest(McpTestCase):
    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = override_settings(MEDIA_ROOT=directory.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.asset = self.create_asset("V1")

    def add_photo(self, order, content=None):
        if content is None:
            output = BytesIO()
            Image.new("RGB", (2000, 1000), "brown").save(output, "JPEG")
            content = output.getvalue()
        attachment = Attachment(asset=self.asset, order=order)
        attachment.attachment.save(f"{order}.jpg", ContentFile(content))

    def view(self, **arguments):
        response = self.request(
            "tools/call",
            {"name": "view_photos", "arguments": {"number": "V1", **arguments}},
        )
        _text, *images = response.json()["result"]["content"]
        self.assertTrue(all(image["mimeType"] == "image/webp" for image in images))
        return [
            Image.open(BytesIO(base64.b64decode(image["data"]))).size
            for image in images
        ]

    def test_view_photos(self):
        for order in range(8):
            self.add_photo(order)
        self.assertEqual(self.view(), [(600, 300)] * 6)
        self.assertEqual(self.view(page=2), [(600, 300)] * 2)
        self.assertEqual(self.view(photo=8), [(1568, 784)])
        self.assertIn(
            "8 photos", self.call_with_error("view_photos", number="V1", photo=9)
        )

    def test_photo_that_cannot_be_read(self):
        self.add_photo(0, b"not a photo")
        result = self.call("view_photos", number="V1")
        self.assertFalse(result["photos"][0]["is_readable"])
        self.assertEqual(self.view(photo=1), [])

    def test_no_photos(self):
        self.assertEqual(self.call("view_photos", number="V1")["count"], 0)


@override_settings(MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID="1")
@mock.patch("inventory.models.asset.MoneybirdAssetService")
class MoneybirdTest(McpTestCase):
    def test_add(self, service):
        create = service.return_value.create_asset
        create.return_value = {"id": "5"}
        self.create_asset("V1", start_date=date(2026, 1, 1))
        self.call_with_error("add_to_moneybird", number="V1")
        create.assert_not_called()
        self.call("update_asset", number="V1", purchase_value_asset=100)
        self.assertTrue(
            self.call("add_to_moneybird", number="V1")["is_on_moneybird"],
        )
        self.call_with_error("add_to_moneybird", number="V1")
        create.assert_called_once()

    def test_dispose(self, service):
        cases = (("sold", "divest_asset"), ("amortized", "depreciate_asset"))
        for number, (status, method) in enumerate(cases, start=1):
            with self.subTest(status):
                name = f"V{number}"
                self.create_asset(name, moneybird_asset_id=number)
                self.assertIn(
                    "status", self.call_with_error("dispose_on_moneybird", number=name)
                )
                self.call(
                    "change_status",
                    number=name,
                    status=status,
                    date="2026-05-01",
                    comments="Clara",
                )
                dispose = getattr(service.return_value, method)
                dispose.assert_not_called()
                service.return_value.get_asset_financial_info.return_value = {
                    "disposal": {
                        "reason": "divested" if status == "sold" else "out_of_use"
                    }
                }
                self.call("dispose_on_moneybird", number=name)
                self.assertEqual(dispose.call_args.args[:2], (number, "2026-05-01"))
                self.assertIn("Clara", dispose.call_args.args[2])
                self.assertIn(
                    "already", self.call_with_error("dispose_on_moneybird", number=name)
                )
                dispose.assert_called_once()

    def test_not_on_moneybird(self, service):
        self.create_asset("V1", "sold")
        self.call_with_error("dispose_on_moneybird", number="V1")
        service.return_value.divest_asset.assert_not_called()

    def test_error_of_moneybird(self, service):
        self.create_asset("V1", "sold", moneybird_asset_id=1)
        service.return_value.divest_asset.side_effect = Administration.ServerError(500)
        with self.assertLogs("inventory.models.asset", "ERROR"):
            error = self.call_with_error("dispose_on_moneybird", number="V1")
        self.assertIn("500", error)
        self.assertIn("before you try again", error)

    def test_link_and_unlink(self, service):
        service.return_value.get_asset_financial_info.return_value = {
            "id": "5",
            "purchase_value": "250.0",
        }
        self.create_asset("V1")
        self.create_asset("V2")
        for moneybird_id in ("abc", ""):
            self.call_with_error(
                "link_to_moneybird", number="V1", moneybird_id=moneybird_id
            )
        asset = self.call("link_to_moneybird", number="V1", moneybird_id="5")
        self.assertTrue(asset["is_on_moneybird"])
        self.assertEqual(asset["purchase_value_asset"], "250.00")
        for number in ("V1", "V2"):
            self.call_with_error("link_to_moneybird", number=number, moneybird_id="5")
        asset = self.call("unlink_from_moneybird", number="V1")
        self.assertFalse(asset["is_on_moneybird"])
        self.call_with_error("unlink_from_moneybird", number="V1")
        service.return_value.delete_asset.assert_not_called()

    def test_refresh(self, service):
        get = service.return_value.get_asset_financial_info
        get.return_value = {"current_value": "75.0"}
        self.create_asset("V1", moneybird_asset_id=5)
        asset = self.call("refresh_from_moneybird", number="V1")
        self.assertEqual(asset["current_value"], "75.00")
        get.side_effect = Administration.ServerError(500)
        self.assertIn(
            "reached", self.call_with_error("refresh_from_moneybird", number="V1")
        )
        get.side_effect = Administration.NotFound(404)
        asset = self.call("refresh_from_moneybird", number="V1")
        self.assertIn("no longer", asset["warning"])
        self.assertFalse(asset["is_on_moneybird"])
        self.call_with_error("refresh_from_moneybird", number="V1")
