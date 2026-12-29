from unittest import mock

from django.test import TestCase, override_settings

from inventory.models.asset import Asset
from inventory.models.category import Category
from inventory.models.collection import Collection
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

    def test_assets_are_renamed(self, service):
        category = Category.objects.create(name="Violen", name_singular="Viool")
        collection = Collection.objects.create(name="Zakelijk")
        for name, moneybird_id in [("V11", 1), ("V12", 2), ("V13", None)]:
            Asset.objects.create(
                name=name,
                category=category,
                collection=collection,
                moneybird_asset_id=moneybird_id,
            )
        service.return_value.list_assets.side_effect = [
            [
                {"id": "1", "name": "V11"},
                {"id": "2", "name": "Viool V12"},
                {"id": "3", "name": "V13: Bernadel"},
            ],
            [],
        ]

        with mock.patch.object(Asset, "refresh_from_moneybird"):
            stats = sync_unlinked_moneybird_assets.call()

        self.assertEqual(
            service.return_value.update_asset.call_args_list,
            [mock.call("1", name="Viool V11"), mock.call("3", name="Viool V13")],
        )
        self.assertEqual((stats["newly_linked"], stats["renamed"]), (1, 2))
