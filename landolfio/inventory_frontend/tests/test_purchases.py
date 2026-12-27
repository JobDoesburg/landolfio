from datetime import date
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import mock
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from PIL import Image

from accounting.models import Contact
from inventory.models.asset import Asset
from inventory.models.collection import Collection
from inventory.models.purchase import (
    AssetPeriod,
    Purchase,
    PurchaseDocument,
    PurchaseItem,
)
from inventory.models.sale import Sale
from inventory.numbers import get_next_numbers
from inventory.resource_types import AssetResourceType
from inventory.tasks import sync_unlinked_moneybird_assets
from inventory_frontend.forms import PurchaseForm
from inventory_frontend.purchases import describe_purchase
from inventory_frontend.tests.base import FrontendTestCase
from moneybird.webhooks.events import WebhookEvent

MONEYBIRD_DATA = {
    "id": "111",
    "purchase_date": "2024-05-01",
    "purchase_value": "900.0",
    "current_value": "700.0",
    "disposal": None,
}


class PurchaseTestCase(FrontendTestCase):
    trial_features = ()

    def setUp(self):
        super().setUp()
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        settings = override_settings(
            MEDIA_ROOT=storage.name, TRIAL_FEATURES=self.trial_features
        )
        settings.enable()
        self.addCleanup(settings.disable)
        moneybird = mock.patch("inventory.models.asset.MoneybirdAssetService")
        self.moneybird = moneybird.start()
        self.addCleanup(moneybird.stop)
        period = mock.patch(
            "inventory.models.purchase.MoneybirdAssetService", self.moneybird
        )
        period.start()
        self.addCleanup(period.stop)

    def tearDown(self):
        writes = [
            call
            for call in self.moneybird.return_value.method_calls
            if call[0] != "get_asset_financial_info"
        ]
        self.assertEqual(writes, [])

    def create_purchase(self, prices=(), kind="vat", **kwargs):
        kwargs.setdefault("collection", self.collection)
        kwargs.setdefault("ordered_on", date(2026, 5, 1))
        kwargs.setdefault("is_trial", Purchase.is_on_trial())
        purchase = Purchase.objects.create(supplier="Shop", kind=kind, **kwargs)
        for price in prices:
            PurchaseItem.objects.create(
                purchase=purchase,
                category=self.violins,
                size=self.size,
                price=price if price is None else Decimal(price),
            )
        return purchase

    def get_lines(self, *lines, **data):
        names = ("quantity", "category", "size", "description", "price", "price_for")
        lines = [line if len(line) == 6 else (*line, "each") for line in lines]
        values = {
            name: [str(line[i]) for line in lines] for i, name in enumerate(names)
        }
        return {
            "supplier": "Shop",
            "kind": "vat",
            "collection": self.collection.pk,
            "ordered_on": "2026-05-01",
            "currency": "EUR",
            "vat": "included",
            **values,
            **data,
        }

    def receive(self, purchase, numbers=(), assets=(), action="receive", **data):
        """Receive items, given a number for each of them, or that have an asset."""
        numbers = dict(numbers)
        fields = {f"received-{item.pk}": "1" for item in assets}
        for item in purchase.items.filter(asset=None, delivered_on=None):
            fields |= {
                f"item-{item.pk}-category": item.category_id or "",
                f"item-{item.pk}-size": item.size_id or "",
                f"item-{item.pk}-description": item.description,
                f"item-{item.pk}-number": numbers.get(item, item.number),
            }
        return self.client.post(
            purchase.get_absolute_url(),
            {
                "action": action,
                "new_status": "available",
                "status_date": "2026-05-10",
            }
            | fields
            | data,
        )

    def get_costs(self, purchase):
        return list(purchase.get_costs().values())


class CostTest(PurchaseTestCase):
    def test_extra_costs_are_divided_by_price(self):
        purchase = self.create_purchase(
            ["420", "90"], kind="margin", extra_costs=Decimal("25.50")
        )
        self.assertEqual(
            self.get_costs(purchase), [Decimal("441.00"), Decimal("94.50")]
        )

    def test_costs_are_exactly_the_total(self):
        purchase = self.create_purchase(
            ["10"] * 3, extra_costs=Decimal("0.01"), vat="none"
        )
        costs = self.get_costs(purchase)
        self.assertEqual(sum(costs), Decimal("30.01"))
        self.assertLessEqual(max(costs) - min(costs), Decimal("0.01"))

    def test_vat_is_taken_off(self):
        purchase = self.create_purchase(["242", "121"], extra_costs=Decimal("36.30"))
        self.assertEqual(sum(self.get_costs(purchase)), Decimal("330.00"))
        purchase.kind = "private"
        self.assertEqual(sum(self.get_costs(purchase)), Decimal("399.30"))

    def test_with_or_without_vat(self):
        private = Collection.objects.create(name="Private", commerce=False)
        cases = (
            ("included", "121.00", "100.00", "121.00"),
            ("excluded", "146.41", "121.00", "146.41"),
            ("none", "121.00", "121.00", "121.00"),
        )
        for vat, to_pay, cost, private_cost in cases:
            with self.subTest(vat):
                purchase = self.create_purchase(["121"], vat=vat)
                self.assertEqual(purchase.invoice_total, Decimal(to_pay))
                self.assertEqual(self.get_costs(purchase), [Decimal(cost)])
                purchase.collection = private
                self.assertEqual(self.get_costs(purchase), [Decimal(private_cost)])

    def test_adding_vat_does_not_change_the_costs(self):
        for price in ("0.01", "0.07", "9.99", "100.01", "333.33"):
            with self.subTest(price):
                purchase = self.create_purchase([price], vat="excluded")
                self.assertEqual(self.get_costs(purchase), [Decimal(price)])

    def test_customs(self):
        purchase = self.create_purchase(
            ["300", "100", None],
            vat="none",
            customs_costs=Decimal("40"),
            import_vat=Decimal("92.40"),
        )
        self.assertEqual(self.get_costs(purchase), [])
        purchase.items.filter(price=None).update(is_cancelled=True)
        self.assertEqual(self.get_costs(purchase), [Decimal("330"), Decimal("110")])
        purchase.collection = Collection.objects.create(name="Private", commerce=False)
        self.assertEqual(sum(self.get_costs(purchase)), Decimal("532.40"))

    def test_missing_prices(self):
        purchase = self.create_purchase(["50", None], kind="private")
        self.assertEqual(self.get_costs(purchase), [Decimal("50.00")])
        purchase.extra_costs = Decimal("5")
        self.assertEqual(self.get_costs(purchase), [])

    def test_free_instruments_share_the_costs(self):
        purchase = self.create_purchase(
            ["0", "0"], kind="private", extra_costs=Decimal("10")
        )
        self.assertEqual(self.get_costs(purchase), [Decimal("5.00")] * 2)


class PurchaseFormTest(PurchaseTestCase):
    def create(self, *lines, **data):
        return self.client.post(
            self.url("purchase_create"), self.get_lines(*lines, **data)
        )

    def test_several_instruments(self):
        response = self.create(
            (3, self.violins.pk, self.size.pk, "Student", "242"),
            (1, self.cellos.pk, "", "", ""),
            (1, "", "", "", ""),
        )
        purchase = Purchase.objects.get()
        self.assertRedirects(response, purchase.get_absolute_url())
        self.assertEqual(purchase.created_by, self.user)
        items = [(i.category, i.price, i.description) for i in purchase.items.all()]
        self.assertEqual(
            items,
            [(self.violins, Decimal("242"), "Student")] * 3 + [(self.cellos, None, "")],
        )
        self.assertFalse(Asset.objects.exists())

    def test_errors_keep_what_was_typed(self):
        response = self.create(
            (2, "", "", "", "100"), (1, self.cellos.pk, "", "Good", "5")
        )
        self.assertContains(response, "Kies wat het is, of omschrijf het.")
        self.assertContains(response, 'value="Good"')
        response = self.create((1, "", "", "", ""))
        self.assertContains(response, "Vul minstens één instrument in.")
        response = self.create((101, self.violins.pk, "", "", ""))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Purchase.objects.exists())

    def test_link_must_be_a_web_address(self):
        response = self.create(
            (1, self.violins.pk, "", "", ""), url="javascript:alert(1)"
        )
        self.assertTrue(response.context["form"].errors["url"])

    def test_supplier_is_a_known_contact(self):
        contact = Contact.objects.create(company_name="Shop")
        self.create((1, self.violins.pk, "", "", ""), contact_id=contact.pk)
        purchase = Purchase.objects.get()
        self.assertEqual(purchase.contact, contact)
        response = self.client.get(self.url("purchase_update", purchase.pk))
        self.assertContains(response, f'value="{contact.pk}"')

    def test_existing_instruments(self):
        sold = self.create_asset("V1", "sold")
        expected = self.create_asset("V2", "to_be_delivered")
        present = self.create_asset("V3", start_date=date(2026, 4, 2))
        self.create(
            assets=[sold.pk, present.pk], asset_price=["300", ""], numbers="v 2"
        )
        items = {item.asset: item for item in PurchaseItem.objects.all()}
        self.assertEqual(items[sold].price, Decimal("300"))
        self.assertIsNone(items[sold].delivered_on)
        self.assertIsNone(items[expected].delivered_on)
        self.assertEqual(items[present].delivered_on, date(2026, 4, 2))

        response = self.create(assets=[sold.pk], asset_price=[""])
        self.assertContains(response, "Dit hoort al bij een inkoop: V1")
        response = self.create(numbers="V99")
        self.assertContains(response, "Dit nummer kennen we niet: V99")
        self.assertEqual(Purchase.objects.count(), 1)

    def test_delivered_instruments_are_not_in_a_second_purchase(self):
        asset = self.create_asset("V1", start_date=date(2026, 4, 2))
        self.create(assets=[asset.pk], asset_price=["300"])
        self.assertIsNotNone(PurchaseItem.objects.get().delivered_on)
        response = self.create(assets=[asset.pk], asset_price=["300"])
        self.assertContains(response, "Dit hoort al bij een inkoop: V1")
        asset.create_status_change("sold", date(2026, 6, 1))
        self.create(assets=[asset.pk], asset_price=["200"])
        self.assertEqual(Purchase.objects.count(), 2)

    def test_sent_twice(self):
        page = self.client.get(self.url("purchase_create"))
        form_id = page.context["form"]["form_id"].value()
        self.assertContains(page, form_id)
        line = (1, self.violins.pk, "", "", "100")
        self.create(line, form_id=form_id)
        purchase = Purchase.objects.get()
        response = self.create(line, form_id=form_id)
        self.assertRedirects(response, purchase.get_absolute_url())
        with mock.patch.object(
            PurchaseForm, "find_saved", side_effect=[None, purchase]
        ):
            response = self.create(line, form_id=form_id)
        self.assertRedirects(response, purchase.get_absolute_url())
        self.assertEqual(PurchaseItem.objects.count(), 1)
        self.create(line, form_id=uuid4())
        self.assertEqual(Purchase.objects.count(), 2)

    def test_foreign_currency_by_mistake(self):
        line = (1, self.violins.pk, "", "", "121")
        self.create(line, currency="USD", vat="none")
        purchase = Purchase.objects.get()
        self.assertEqual(purchase.vat, "none")
        url = self.url("purchase_update", purchase.pk)
        self.client.post(url, self.get_lines(currency="EUR"))
        purchase.refresh_from_db()
        self.assertEqual(self.get_costs(purchase), [Decimal("100.00")])

    def test_vat_has_to_be_chosen(self):
        response = self.create((1, self.violins.pk, "", "", "121"), vat="")
        self.assertIn("vat", response.context["form"].errors)
        self.assertFalse(Purchase.objects.exists())

    def test_add_to_an_existing_purchase(self):
        purchase = self.create_purchase(["10"])
        response = self.client.post(
            self.url("purchase_update", purchase.pk),
            self.get_lines((2, self.cellos.pk, "", "", "20"), supplier="Other shop"),
        )
        self.assertRedirects(response, purchase.get_absolute_url())
        purchase.refresh_from_db()
        self.assertEqual(purchase.supplier, "Other shop")
        self.assertEqual(purchase.items.count(), 3)

    def test_buy_back_is_filled_in(self):
        asset = self.create_asset("V1", "rented")
        buyer = Contact.objects.create(first_name="Clara", last_name="Schumann")
        change = asset.create_status_change("sold", date(2026, 3, 1))
        change.contact = buyer
        change.save()
        page = self.client.get(self.url("detail", asset.pk))
        self.assertContains(page, "?asset=V1")
        self.assertContains(page, "Teruggekocht")
        response = self.client.get(self.url("purchase_create"), {"asset": "V1"})
        form = response.context["form"]
        self.assertEqual(form["kind"].value(), "private")
        self.assertEqual(form["contact_id"].value(), buyer.pk)
        self.assertEqual(response.context["picked"][0]["asset"], asset)


class ReceiveTest(PurchaseTestCase):
    def test_part_of_the_purchase(self):
        purchase = self.create_purchase(["121", "121", "242"])
        first, second, third = purchase.items.all()
        response = self.receive(
            purchase,
            {first: " v 10 ", third: "V11"},
            location=self.shop.pk,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            set(Asset.objects.values_list("name", "purchase_value_asset")),
            {("V 10", Decimal("100")), ("V11", Decimal("200"))},
        )
        asset = Asset.objects.get(name="V11")
        self.assertEqual(asset.current_status, "available")
        self.assertEqual(asset.location, self.shop)
        self.assertEqual(asset.start_date, date(2026, 5, 10))
        self.assertFalse(asset.is_margin_asset)
        self.assertIsNone(asset.moneybird_asset_id)
        second.refresh_from_db()
        self.assertIsNone(second.delivered_on)
        page = self.client.get(response["Location"])
        self.assertContains(page, "1 instrument is nog niet binnen")
        self.assertContains(page, 'Binnen <span class="small">2 van 3</span>')

    def test_nothing_is_received_if_one_number_is_wrong(self):
        self.create_asset("V1")
        purchase = self.create_purchase(["1", "1", "1"])
        first, second, third = purchase.items.all()
        response = self.receive(purchase, {first: "v-1", second: "V2", third: "v 2"})
        self.assertContains(response, "Dit nummer bestaat al.", count=2)
        self.assertContains(response, 'value="V2"')
        self.assertEqual(Asset.objects.count(), 1)
        response = self.receive(purchase, {first: "", second: "", third: ""})
        self.assertContains(response, "Vul het nummer in")
        response = self.receive(purchase, {first: "V3"}, new_status="sold")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Asset.objects.count(), 1)

    def test_expected_instrument_keeps_its_data(self):
        asset = self.create_asset("V1", "to_be_delivered", listing_price=500)
        purchase = self.create_purchase(kind="margin")
        item = PurchaseItem.objects.create(
            purchase=purchase, category=self.violins, asset=asset, price=Decimal("80")
        )
        self.receive(purchase, assets=[item])
        asset = Asset.objects.get()
        self.assertEqual(asset.current_status, "available")
        self.assertEqual(asset.listing_price, 500)
        self.assertEqual(asset.purchase_value_asset, Decimal("80"))
        self.assertTrue(asset.is_margin_asset)
        self.assertFalse(AssetPeriod.objects.exists())

    def test_next_numbers(self):
        self.create_asset("V009")
        self.create_asset("v-11")
        self.assertEqual(get_next_numbers("V008", 3), ["V008", "V010", "V011"])
        self.assertEqual(get_next_numbers("V10", 2), ["V10", "V12"])
        self.assertEqual(get_next_numbers("VX", 2), [])
        url = self.url("next_numbers")
        response = self.client.get(url, {"start": "v10", "count": "2"})
        self.assertEqual(response.json(), ["V10", "V12"])
        for count in ("", "0", "101", "x"):
            response = self.client.get(url, {"start": "V10", "count": count})
            self.assertEqual(response.json(), [])


class BuyBackTest(PurchaseTestCase):
    def setUp(self):
        super().setUp()
        self.asset = self.create_asset(
            "V1",
            moneybird_asset_id=111,
            moneybird_data=MONEYBIRD_DATA,
            purchase_value_asset=Decimal("900"),
            current_value=Decimal("700"),
            start_date=date(2024, 5, 1),
        )
        self.asset.create_status_change("sold", date(2026, 3, 1))
        self.purchase = self.create_purchase(kind="private")
        self.item = PurchaseItem.objects.create(
            purchase=self.purchase,
            category=self.violins,
            asset=self.asset,
            price=Decimal("400"),
        )

    def buy_back(self, **data):
        return self.receive(self.purchase, assets=[self.item], **data)

    def test_new_period(self):
        page = self.client.get(self.purchase.get_absolute_url())
        self.assertContains(page, "daar staat dit nog als actief: V1")
        self.assertEqual(self.buy_back().status_code, 302)
        asset = Asset.objects.get()
        self.assertEqual(asset.pk, self.asset.pk)
        self.assertEqual(asset.current_status, "available")
        self.assertIsNone(asset.moneybird_asset_id)
        self.assertIsNone(asset.current_value)
        self.assertEqual(asset.purchase_value_asset, Decimal("400"))
        self.assertEqual(asset.start_date, date(2026, 5, 10))
        self.assertTrue(asset.is_margin_asset)
        period = asset.earlier_periods.get()
        self.assertEqual(period.moneybird_asset_id, 111)
        self.assertEqual(period.purchase_value, Decimal("900"))
        self.assertEqual(period.started_on, date(2024, 5, 1))
        self.assertEqual(period.ended_on, date(2026, 3, 1))
        page = self.client.get(self.url("detail", asset.pk))
        self.assertContains(page, "Eerdere periodes")
        self.assertContains(page, "in Moneybird nog actief")

    def test_every_buy_back_has_its_own_price(self):
        for _item in range(2):
            PurchaseItem.objects.create(
                purchase=self.purchase, category=self.violins, price=Decimal("10")
            )
        counts = [i.same_count for i in describe_purchase(self.purchase).rows]
        self.assertEqual(counts, [0, 2, 0])
        self.buy_back()
        purchase = Purchase.objects.get()
        counts = [i.same_count for i in describe_purchase(purchase).rows]
        self.assertEqual(counts, [0, 2, 0])

    def test_not_before_the_sale(self):
        response = self.buy_back(status_date="2026-02-01")
        self.assertContains(response, "De status is na deze datum al gewijzigd.")
        self.assertFalse(AssetPeriod.objects.exists())
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.moneybird_asset_id, 111)

    def test_old_moneybird_asset_stays_with_the_earlier_period(self):
        self.buy_back()
        event = WebhookEvent("company_assets_asset_updated")
        data = MONEYBIRD_DATA | {"name": "V1", "disposal": {"reason": "divested"}}
        self.moneybird.return_value.get_asset_financial_info.return_value = data
        value_change = {"id": "999", "asset_id": "111", "amount": "-700.0"}
        AssetResourceType.process_webhook_event("111", value_change, event)
        asset = Asset.objects.get()
        self.assertIsNone(asset.moneybird_asset_id)
        period = asset.earlier_periods.get()
        self.assertEqual(period.disposal, "divested")
        self.assertFalse(period.is_open_on_moneybird)

        response = self.client.post(
            self.url("link_moneybird", asset.pk),
            {"moneybird_asset_id": "111"},
            follow=True,
        )
        self.assertContains(response, "van vóór de terugkoop")
        with (
            mock.patch("inventory.tasks.MoneybirdAssetService") as service,
            override_settings(
                MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID="1",
                MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID=None,
            ),
        ):
            service.return_value.list_assets.return_value = [
                {"id": "111", "name": "Viool V1"}
            ]
            stats = sync_unlinked_moneybird_assets.call()
        self.assertEqual(stats["already_linked"], 1)
        self.assertIsNone(Asset.objects.get().moneybird_asset_id)

        AssetResourceType.process_webhook_event("111", None, event)
        self.assertIsNone(asset.earlier_periods.get().moneybird_asset_id)

    def test_new_moneybird_asset_is_linked(self):
        self.buy_back()
        data = MONEYBIRD_DATA | {"id": "222", "name": "V1", "purchase_value": 400}
        self.moneybird.return_value.get_asset_financial_info.return_value = data
        with mock.patch.object(Asset, "__str__", return_value="V1"):
            AssetResourceType.process_webhook_event(
                "222", data, WebhookEvent("company_assets_asset_created")
            )
        self.assertEqual(Asset.objects.get().moneybird_asset_id, 222)
        self.assertEqual(AssetPeriod.objects.get().moneybird_asset_id, 111)
        purchase = describe_purchase(Purchase.objects.get())
        self.assertEqual(purchase.to_book, [])

    def test_sold_and_bought_back_again(self):
        self.buy_back()
        asset = Asset.objects.get()
        asset.create_status_change("sold", date(2026, 6, 1))
        second = self.create_purchase(kind="private")
        item = PurchaseItem.objects.create(
            purchase=second, category=self.violins, asset=asset, price=Decimal("50")
        )
        self.receive(second, assets=[item], status_date="2026-07-01")
        self.item.refresh_from_db()
        self.assertEqual(self.item.earlier_period.purchase_value, Decimal("400"))
        self.client.post(
            self.purchase.get_absolute_url(),
            {"action": "invoice", f"price-{self.item.pk}": "999"},
        )
        self.assertEqual(Asset.objects.get().purchase_value_asset, Decimal("50"))


class PurchaseDetailTest(PurchaseTestCase):
    def test_invoice(self):
        purchase = self.create_purchase(["121", None])
        first, second = purchase.items.all()
        self.receive(purchase, {first: "V1", second: "V2"})
        linked = Asset.objects.get(name="V2")
        Asset.objects.filter(pk=linked.pk).update(
            moneybird_asset_id=5, purchase_value_asset=Decimal("77")
        )
        response = self.client.post(
            purchase.get_absolute_url(),
            {
                "action": "invoice",
                f"price-{first.pk}": "121",
                f"price-{second.pk}": "242",
                "extra_costs": "36.30",
                "vat": "included",
                "invoice_date": "2026-05-03",
                "invoice_number": "F1",
            },
        )
        self.assertRedirects(response, purchase.get_absolute_url())
        asset = Asset.objects.get(name="V1")
        self.assertEqual(asset.purchase_value_asset, Decimal("110"))
        self.assertEqual(asset.start_date, date(2026, 5, 3))
        linked.refresh_from_db()
        self.assertEqual(linked.purchase_value_asset, Decimal("77"))
        page = self.client.get(purchase.get_absolute_url())
        self.assertContains(page, "€77,00 in Moneybird")
        self.assertContains(page, "€399,30")

        response = self.client.post(
            purchase.get_absolute_url(),
            {"action": "invoice", f"price-{first.pk}": "-5"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["invoice_form"].errors)

    def test_invoice_that_was_opened_before_something_was_added(self):
        purchase = self.create_purchase(["10", "20"])
        first, second = purchase.items.all()
        self.client.post(
            purchase.get_absolute_url(),
            {"action": "invoice", "vat": "included", f"price-{first.pk}": "11"},
        )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.price, second.price), (Decimal("11"), Decimal("20")))

    def test_received_twice(self):
        purchase = self.create_purchase(["10"])
        item = purchase.items.get()
        self.receive(purchase, {item: "V1"})
        self.receive(purchase, {item: "V1"})
        asset = Asset.objects.get()
        self.assertEqual(asset.status_changes.count(), 1)

    def test_documents(self):
        purchase = self.create_purchase(["1"])
        image = BytesIO()
        Image.new("RGB", (5, 5)).save(image, "PNG")
        files = [
            SimpleUploadedFile("Invoice.PDF", b"%PDF-1.4 test"),
            SimpleUploadedFile("receipt.png", image.getvalue()),
            SimpleUploadedFile("page.pdf", b"<script>alert(1)</script>"),
            SimpleUploadedFile("page.svg", b"<svg onload='alert(1)'/>"),
        ]
        response = self.client.post(
            purchase.get_absolute_url(),
            {"action": "upload", "files": files},
            follow=True,
        )
        self.assertContains(response, "page.pdf kan niet worden toegevoegd")
        self.assertContains(response, "page.svg kan niet worden toegevoegd")
        pdf, photo = PurchaseDocument.objects.all()
        response = self.client.get(self.url("purchase_document", purchase.pk, pdf.pk))
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4 test")
        other = self.create_purchase()
        response = self.client.get(self.url("purchase_document", other.pk, pdf.pk))
        self.assertEqual(response.status_code, 404)

        storage, name = photo.file.storage, photo.file.name
        self.assertTrue(storage.exists(name))
        self.client.post(
            purchase.get_absolute_url(),
            {"action": "delete_document", "document": photo.pk},
        )
        self.assertFalse(storage.exists(name))
        self.client.logout()
        response = self.client.get(self.url("purchase_document", purchase.pk, pdf.pk))
        self.assertEqual(response.status_code, 302)

    def test_delete(self):
        purchase = self.create_purchase(["1"])
        self.receive(purchase, {purchase.items.get(): "V1"})
        self.client.post(purchase.get_absolute_url(), {"action": "delete"})
        self.assertTrue(Purchase.objects.exists())
        empty = self.create_purchase(["1"])
        self.client.post(empty.get_absolute_url(), {"action": "delete"})
        self.assertEqual(Purchase.objects.get(), purchase)

    def test_trade_in_belongs_to_its_sale(self):
        purchase = self.create_purchase(["300"], kind="private")
        sale = Sale.objects.create(
            customer="Clara", sold_on=date(2026, 5, 1), trade_in=purchase
        )
        page = self.client.get(purchase.get_absolute_url())
        self.assertNotContains(page, 'value="delete"')
        self.client.post(purchase.get_absolute_url(), {"action": "delete"})
        sale.refresh_from_db()
        self.assertEqual(sale.trade_in, purchase)

    def test_deleted_asset(self):
        purchase = self.create_purchase(["10"])
        self.receive(purchase, {purchase.items.get(): "V1"})
        Asset.objects.get().delete()
        self.assertEqual(self.client.get(purchase.get_absolute_url()).status_code, 200)

    def test_private_collection_is_not_for_moneybird(self):
        collection = Collection.objects.create(name="Private", commerce=False)
        purchase = self.create_purchase(["10"], collection=collection)
        self.receive(purchase, {purchase.items.get(): "V1"})
        self.assertTrue(Asset.objects.get().is_margin_asset)
        page = self.client.get(purchase.get_absolute_url())
        self.assertNotContains(page, "Nog te doen in Moneybird")

    def test_private_collection_does_not_get_vat_back(self):
        private = Collection.objects.create(name="Private", commerce=False)
        cases = (
            (private, "121.00", "krijgen we voor een"),
            (self.collection, "100.00", "die we terugkrijgen"),
        )
        for number, (collection, value, text) in enumerate(cases, start=1):
            with self.subTest(collection):
                purchase = self.create_purchase(["121"], collection=collection)
                page = self.client.get(purchase.get_absolute_url())
                self.assertContains(page, text)
                self.receive(purchase, {purchase.items.get(): f"V{number}"})
                asset = Asset.objects.get(name=f"V{number}")
                self.assertEqual(asset.purchase_value_asset, Decimal(value))

    def test_vat_is_only_a_question_for_a_supplier(self):
        for kind, is_question in (("vat", True), ("margin", False), ("private", False)):
            with self.subTest(kind):
                purchase = self.create_purchase(["10"], kind=kind)
                page = self.client.get(purchase.get_absolute_url())
                self.assertEqual(
                    "vat" in page.context["invoice_form"].fields, is_question
                )

    def test_invoice_of_the_customs(self):
        purchase = self.create_purchase(
            ["300", "100"], vat="none", currency="USD", paid_amount=Decimal("360")
        )
        items = list(purchase.items.all())
        self.receive(purchase, {items[0]: "V1", items[1]: "V2"})
        url = purchase.get_absolute_url()
        data = {
            "action": "invoice",
            "vat": "none",
            "paid_amount": "360",
            "customs_costs": "40",
            "import_vat": "84",
            **{f"price-{item.pk}": item.price for item in items},
        }
        self.assertRedirects(self.client.post(url, data), url)
        values = Asset.objects.order_by("name").values_list("purchase_value_asset")
        self.assertEqual(
            [value for (value,) in values], [Decimal("300"), Decimal("100")]
        )
        page = self.client.get(url)
        self.assertContains(page, "€400,00")
        self.assertContains(page, "staan op een eigen factuur")
        data |= {"customs_costs": "", "import_vat": ""}
        self.client.post(url, data)
        purchase = Purchase.objects.get()
        self.assertEqual((purchase.customs_costs, purchase.import_vat), (0, 0))
        self.assertEqual(sum(self.get_costs(purchase)), Decimal("360"))


class PurchaseListTest(PurchaseTestCase):
    def get_purchases(self, **params):
        response = self.client.get(self.url("purchases"), params)
        return response.context["purchases"], response

    def test_states(self):
        underway = self.create_purchase(["10", "10"])
        booking = self.create_purchase(["10"])
        self.receive(booking, {booking.items.get(): "V1"})
        finished = self.create_purchase()
        self.client.post(finished.get_absolute_url(), {"action": "finish"})
        self.create_asset("V9", "to_be_delivered")

        purchases, response = self.get_purchases()
        self.assertEqual(purchases, [underway])
        self.assertEqual([s["count"] for s in response.context["states"]], [1, 1, 1])
        self.assertContains(response, 'name="asset" value="V9"')
        self.assertEqual(self.get_purchases(state="booking")[0], [booking])
        self.assertEqual(self.get_purchases(state="finished")[0], [finished])
        self.assertEqual(self.get_purchases(q="v1")[0], [booking])
        self.assertEqual(len(self.get_purchases(q="shop")[0]), 3)
        self.assertEqual(self.get_purchases(q="nothing")[0], [])
        dashboard = self.client.get(self.url("dashboard"))
        self.assertEqual(
            dashboard.context["purchase_counts"], {"on_the_way": 1, "to_book": 1}
        )
        self.client.post(finished.get_absolute_url(), {"action": "reopen"})
        self.assertEqual(len(self.get_purchases(state="booking")[0]), 2)

    def test_queries_do_not_grow(self):
        counts = []
        for _round in range(2):
            for _purchase in range(3):
                purchase = self.create_purchase(["10"] * 4)
                items = list(purchase.items.all())[:2]
                self.receive(purchase, {i: f"V{i.pk}" for i in items})
            with CaptureQueriesContext(
                connection,
            ) as queries:
                self.get_purchases()
            counts.append(len(queries))
        self.assertEqual(*counts)

    def test_customer_mode(self):
        purchase = self.create_purchase(["10"])
        self.client.post(self.url("customer_mode"))
        for url in (
            self.url("purchases"),
            self.url("purchase_create"),
            purchase.get_absolute_url(),
        ):
            self.assertRedirects(self.client.get(url), self.url("list"))
