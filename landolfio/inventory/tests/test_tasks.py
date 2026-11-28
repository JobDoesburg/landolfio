from unittest import mock

from django.test import TestCase, override_settings

from inventory.tasks import sync_unlinked_moneybird_assets
from moneybird.administration import Administration


@override_settings(
    MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID="1",
    MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID="2",
)
@mock.patch("inventory.tasks.MoneybirdAssetService")
class SyncUnlinkedMoneybirdAssetsTest(TestCase):
    def test_connection_error_is_logged_as_warning(self, service):
        service.return_value.list_assets.side_effect = Administration.ConnectionError(
            "Read timed out"
        )

        with self.assertLogs("inventory.tasks", level="WARNING") as logs:
            stats = sync_unlinked_moneybird_assets.call()

        self.assertEqual({r.levelname for r in logs.records}, {"WARNING"})
        self.assertEqual(service.return_value.list_assets.call_count, 2)
        self.assertEqual(stats["total_fetched"], 0)

    def test_unexpected_error_is_logged_as_error(self, service):
        service.return_value.list_assets.side_effect = Administration.Unauthorized(401)

        with self.assertLogs("inventory.tasks", level="ERROR"):
            sync_unlinked_moneybird_assets.call()
