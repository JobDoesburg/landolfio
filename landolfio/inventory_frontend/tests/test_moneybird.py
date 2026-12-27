from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings

from inventory.models.asset import Asset
from inventory_frontend.tests.base import FrontendTestCase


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
