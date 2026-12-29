from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings

from inventory.models.asset import Asset
from inventory.models.status_type import StatusType
from inventory.resource_types import AssetResourceType
from inventory.tasks import sync_unlinked_moneybird_assets
from inventory_frontend.tests.base import FrontendTestCase
from moneybird.administration import Administration
from moneybird.webhooks.events import WebhookEvent


@mock.patch("inventory.models.asset.MoneybirdAssetService")
class MoneybirdActionsTest(FrontendTestCase):
    @override_settings(MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID="1")
    def test_asset_is_created_only_once(self, service):
        service.return_value.create_asset.return_value = {"id": "5"}
        asset = self.create_asset(
            "V1", start_date=date(2026, 1, 1), purchase_value_asset=100
        )
        opened_earlier = Asset.objects.get(pk=asset.pk)
        asset.create_on_moneybird()
        with self.assertRaises(ValueError):
            opened_earlier.create_on_moneybird()
        service.return_value.create_asset.assert_called_once()
        self.assertEqual(Asset.objects.get().moneybird_asset_id, 5)

    def test_deleting_needs_permission(self, service):
        asset = self.create_asset("V1", moneybird_asset_id=5)
        url = self.url("delete_moneybird", asset.pk)
        panel_url = self.url("moneybird_panel", asset.pk)
        admin, colleague = self.user, get_user_model().objects.create_user("colleague")
        with mock.patch.object(Asset, "refresh_from_moneybird", return_value=None):
            self.client.force_login(colleague)
            self.assertEqual(self.client.post(url).status_code, 403)
            self.assertNotContains(self.client.post(panel_url), url)
            service.return_value.delete_asset.assert_not_called()

            self.client.force_login(admin)
            self.assertContains(self.client.post(panel_url), url)
            self.client.post(url)
        service.return_value.delete_asset.assert_called_once_with(5)

    def test_unlinked_assets_stay_apart(self, service):
        asset = self.create_asset(
            "V1", moneybird_asset_id=5, disposal="divested", current_value=100
        )
        self.client.post(self.url("unlink_moneybird", asset.pk))
        asset.refresh_from_db()
        self.assertEqual(
            (asset.moneybird_asset_id, asset.disposal, asset.current_value),
            (None, None, None),
        )
        data = {"id": "5", "name": "Violin V1"}
        service.return_value.get_asset_financial_info.return_value = data
        updated = WebhookEvent("company_assets_asset_updated")
        AssetResourceType.process_webhook_event("5", data, updated)
        with (
            mock.patch("inventory.tasks.MoneybirdAssetService") as task_service,
            override_settings(
                MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID="1",
                MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID=None,
            ),
        ):
            task_service.return_value.list_assets.return_value = [data]
            sync_unlinked_moneybird_assets.call()
        asset.refresh_from_db()
        self.assertIsNone(asset.moneybird_asset_id)

        self.client.post(
            self.url("link_moneybird", asset.pk), {"moneybird_asset_id": "5"}
        )
        asset.refresh_from_db()
        self.assertEqual(asset.moneybird_asset_id, 5)
        self.assertIsNone(asset.moneybird_unlinked_id)

    def test_change_of_a_part_keeps_the_rest(self, service):
        asset = self.create_asset("V1", moneybird_asset_id=5)
        service.return_value.get_asset_financial_info.return_value = {
            "id": "5",
            "name": "V1",
            "purchase_date": "2026-01-01",
            "current_value": "0.0",
            "sources": [{"id": "7"}],
            "disposal": {"reason": "divested"},
        }
        part = {"id": "9", "asset_id": "5", "amount": "-100.0"}
        event = WebhookEvent("company_assets_asset_updated")
        AssetResourceType.process_webhook_event("5", part, event)
        asset.refresh_from_db()
        self.assertEqual(asset.disposal, "divested")
        self.assertEqual(asset.sources_count, 1)

    def test_asset_that_is_gone_on_moneybird(self, service):
        asset = self.create_asset("V1", moneybird_asset_id=5, disposal="divested")
        service.return_value.get_asset_financial_info.side_effect = (
            Administration.NotFound(404)
        )
        event = WebhookEvent("company_assets_asset_created")
        AssetResourceType.process_webhook_event("5", {"id": "5", "name": "X"}, event)
        asset.refresh_from_db()
        self.assertIsNone(asset.moneybird_asset_id)
        self.assertIsNone(asset.disposal)

    def test_dispose(self, service):
        cases = (
            ("divested", "divest_asset", "Verkocht - Clara"),
            ("out_of_use", "depreciate_asset", "Afgeschreven - Clara"),
        )
        for number, (reason, method, description) in enumerate(cases, start=5):
            with self.subTest(reason):
                asset = self.create_asset(f"V{number}", moneybird_asset_id=number)
                service.return_value.get_asset_financial_info.return_value = {
                    "disposal": {"reason": reason}
                }
                asset.dispose_on_moneybird(reason, date(2026, 5, 1), "Clara")
                getattr(service.return_value, method).assert_called_once_with(
                    number, "2026-05-01", description
                )
                asset.refresh_from_db()
                self.assertEqual(asset.disposal, reason)

    def test_disposal_reasons_of_moneybird(self, service):
        cases = (
            ("sold", "divested", False),
            ("divested", "divested", False),
            ("out_of_use", "out_of_use", True),
            ("something_new", "out_of_use", True),
        )
        for number, (reason, disposal, has_warning) in enumerate(cases, start=5):
            with self.subTest(reason):
                asset = self.create_asset(
                    f"V{number}", "sold", moneybird_asset_id=number
                )
                service.return_value.get_asset_financial_info.return_value = {
                    "disposal": {"reason": reason}
                }
                asset.refresh_from_moneybird()
                asset.refresh_from_db()
                self.assertEqual(asset.disposal, disposal)
                self.assertEqual(asset.has_status_warning, has_warning)

    def test_status_that_does_not_match(self, _service):
        cases = (
            ("V1", "sold", None, True),
            ("V2", "sold", "out_of_use", True),
            ("V3", "sold", "divested", False),
            ("V4", "amortized", "out_of_use", False),
            ("V5", "available", "divested", True),
            ("V6", "available", None, False),
        )
        for number, (name, status, disposal, _mismatch) in enumerate(cases, start=1):
            self.create_asset(
                name, status, moneybird_asset_id=number, disposal=disposal
            )
        self.create_asset("V7", "sold")
        expected = [name for name, *_rest, mismatch in cases if mismatch]
        self.assertEqual(
            sorted(a.name for a in Asset.objects.all() if a.has_status_warning),
            expected,
        )
        names = self.get_names({"warning": "status_mismatch"})
        self.assertEqual(sorted(names), expected)

    def test_names_are_not_html(self, _service):
        StatusType.objects.update_or_create(
            slug="divested", defaults={"name": "<b>Sold</b>"}
        )
        asset = self.create_asset("V1", moneybird_asset_id=5, disposal="divested")
        self.assertNotIn("<b>", asset.financial_status_display)
        self.assertIn("fa-link-slash", asset.financial_status_display)
