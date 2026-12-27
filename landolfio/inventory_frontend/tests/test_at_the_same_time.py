from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from unittest import mock
from uuid import uuid4

from django.db import connection
from django.test import (
    Client,
    TransactionTestCase,
    override_settings,
    skipUnlessDBFeature,
)

from inventory.models.asset import Asset
from inventory.models.purchase import AssetPeriod, Purchase, PurchaseItem
from inventory.models.sale import Sale
from inventory_frontend.tests.base import FrontendTestCase


@skipUnlessDBFeature("has_select_for_update")
@override_settings(TRIAL_FEATURES=[])
class SentAtTheSameTimeTest(TransactionTestCase):
    create_asset = FrontendTestCase.create_asset
    url = FrontendTestCase.url

    def setUp(self):
        FrontendTestCase.setUp(self)

    def post_together(self, url, data):
        barrier = Barrier(3)

        def post(_number):
            try:
                client = Client()
                client.force_login(self.user)
                barrier.wait(timeout=10)
                return client.post(url, data).status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(3) as executor:
            return list(executor.map(post, range(3)))

    def test_purchase(self):
        data = {
            "form_id": uuid4(),
            "supplier": "Shop",
            "kind": "vat",
            "collection": self.collection.pk,
            "ordered_on": "2026-05-01",
            "currency": "EUR",
            "quantity": "1",
            "category": self.violins.pk,
            "size": "",
            "description": "",
            "price": "100",
            "price_for": "each",
        }
        codes = self.post_together(self.url("purchase_create"), data)
        self.assertEqual(codes, [302] * 3)
        self.assertEqual(Purchase.objects.count(), 1)
        self.assertEqual(PurchaseItem.objects.count(), 1)

    def test_sale(self):
        asset = self.create_asset("V1")
        data = {
            "customer": "Clara",
            "sold_on": "2026-05-01",
            "payment_method": "card",
            "send_invoice": "False",
            "assets": [asset.pk],
            "asset_price": ["100"],
        }
        for form_id, codes in ((uuid4(), [302] * 3), ("", [200, 200, 302])):
            with self.subTest(form_id=form_id):
                Sale.objects.all().delete()
                asset.status_changes.filter(new_status="sold").delete()
                url = self.url("sale_create")
                result = self.post_together(url, data | {"form_id": form_id})
                self.assertEqual(sorted(result), codes)
                self.assertEqual(Sale.objects.count(), 1)
                self.assertEqual(asset.status_changes.count(), 2)

    def test_buy_back(self):
        asset = self.create_asset("V1", "sold")
        purchase = Purchase.objects.create(
            supplier="Clara", kind="private", collection=self.collection
        )
        item = PurchaseItem.objects.create(
            purchase=purchase, category=self.violins, asset=asset, price=Decimal(100)
        )
        data = {
            "action": "receive",
            "new_status": "available",
            "status_date": "2026-05-10",
            f"received-{item.pk}": "1",
        }
        self.post_together(purchase.get_absolute_url(), data)
        self.assertEqual(AssetPeriod.objects.count(), 1)
        self.assertEqual(asset.status_changes.count(), 2)
        asset.refresh_from_db()
        self.assertEqual(asset.purchase_value_asset, Decimal(100))

    @override_settings(MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID="1")
    def test_asset_on_moneybird(self):
        asset = self.create_asset(
            "V1", start_date=date(2026, 1, 1), purchase_value_asset=100
        )
        with mock.patch("inventory.models.asset.MoneybirdAssetService") as service:
            service.return_value.create_asset.return_value = {"id": "5"}
            self.post_together(self.url("create_moneybird", asset.pk), {})
            service.return_value.create_asset.assert_called_once()
        self.assertEqual(Asset.objects.get().moneybird_asset_id, 5)
