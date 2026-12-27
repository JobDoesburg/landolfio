from datetime import date
from decimal import Decimal

from django.test import override_settings

from accounting.models import Contact
from inventory.models.asset import Asset
from inventory.models.collection import Collection
from inventory.models.purchase import Purchase
from inventory.models.sale import Sale
from inventory_frontend.tests.base import FrontendTestCase


@override_settings(TRIAL_FEATURES=["purchase", "sale"])
class SaleTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.violin = self.create_asset("V1", size=self.size, listing_price=1210)
        self.bow = self.create_asset("B1", is_margin_asset=True)

    def sell(self, sale=None, **data):
        url = self.url("sale_update", sale.pk) if sale else self.url("sale_create")
        data = {
            "customer": "Clara Schumann",
            "sold_on": "2026-05-01",
            "payment_method": "card",
            "send_invoice": "False",
            "assets": [self.violin.pk, self.bow.pk],
            "asset_price": ["1210", "200"],
        } | data
        return self.client.post(url, data)

    def trade_in(self, price="300"):
        return {
            "quantity": "1",
            "category": self.cellos.pk,
            "size": "",
            "description": "Old cello",
            "price": price,
            "price_for": "each",
        }

    def test_several_instruments_with_a_trade_in(self):
        response = self.sell(
            extra_description="Case", extra_price="90", is_paid="on", **self.trade_in()
        )
        sale = Sale.objects.get()
        self.assertRedirects(response, sale.get_absolute_url())
        self.assertEqual(sale.total, Decimal("1500"))
        self.assertEqual(sale.to_pay, Decimal("1200"))
        self.assertEqual(str(sale.paid_on), "2026-05-01")
        purchase = Purchase.objects.get()
        self.assertEqual(sale.trade_in, purchase)
        self.assertTrue(purchase.is_trial)
        self.assertEqual(purchase.kind, "private")
        self.assertEqual(purchase.supplier, "Clara Schumann")
        page = self.client.get(sale.get_absolute_url())
        self.assertContains(page, "Violin 4/4 V1")
        self.assertContains(page, "Bijzondere regeling: gebruikte goederen", count=1)
        self.assertContains(page, "− €300,00")
        self.assertContains(page, "waarvan €225,62 btw (21%)")
        self.assertContains(page, "€1.200,00")
        page = self.client.get(purchase.get_absolute_url())
        self.assertContains(page, sale.get_absolute_url())
        page = self.client.get(self.url("sale_update", sale.pk))
        self.assertContains(page, 'value="300.00" data-price')
        purchase.extra_costs = Decimal("10")
        purchase.save()
        self.assertEqual(Sale.objects.get().to_pay, Decimal("1200"))

    def test_practice_does_not_change_the_inventory(self):
        self.sell()
        self.assertEqual(Asset.objects.get(name="V1").current_status, "available")
        sale = Sale.objects.get()
        self.sell(sale, assets=[self.bow.pk], asset_price=["150"], **self.trade_in())
        sale = Sale.objects.get()
        self.assertEqual(sale.total, Decimal("150"))
        self.assertContains(
            self.client.get(sale.get_absolute_url()), "De klant krijgt terug"
        )
        self.client.post(sale.get_absolute_url(), {"action": "delete"})
        self.assertFalse(Sale.objects.exists() or Purchase.objects.exists())
        self.assertEqual(Asset.objects.count(), 2)

    @override_settings(TRIAL_FEATURES=[])
    def test_really_sold(self):
        contact = Contact.objects.create(first_name="Clara", last_name="Schumann")
        self.sell(contact_id=contact.pk)
        sale = Sale.objects.get()
        change = self.violin.status_changes.last()
        self.assertEqual((change.new_status, change.contact), ("sold", contact))
        url = sale.get_absolute_url()
        self.assertEqual(self.client.get(f"{url}update/").status_code, 404)
        response = self.client.post(url, {"action": "delete"})
        self.assertEqual(response.status_code, 404)

    @override_settings(TRIAL_FEATURES=[])
    def test_sold_before_the_last_status_change(self):
        self.violin.create_status_change("under_review", date(2026, 5, 20))
        self.sell()
        self.assertEqual(Sale.objects.get().sold_on, date(2026, 5, 1))
        for asset in Asset.objects.all():
            self.assertEqual(asset.current_status, "sold")
        self.assertContains(self.sell(), "Dit is al verkocht of afgeschreven: V1, B1")

    def test_sent_twice(self):
        form_id = self.client.get(self.url("sale_create")).context["form"]["form_id"]
        self.sell(form_id=form_id.value())
        response = self.sell(form_id=form_id.value())
        self.assertRedirects(response, Sale.objects.get().get_absolute_url())

    def test_errors(self):
        self.create_asset("V2", "sold")
        cases = [
            ({"assets": [], "asset_price": []}, "Vul in wat er verkocht wordt."),
            ({"asset_price": ["", "5"]}, "Vul de prijs in van V1."),
            ({"numbers": "V2"}, "Dit is al verkocht of afgeschreven: V2"),
            (self.trade_in(price=""), "Vul in wat de klant voor de inruil krijgt."),
            ({"send_invoice": "True"}, "Vul in naar welk adres de factuur moet."),
            ({"extra_description": "Case", "extra_price": ""}, 'value="Case"'),
        ]
        for data, message in cases:
            with self.subTest(message):
                self.assertContains(self.sell(**data), message)
        self.assertFalse(Sale.objects.exists())
        self.sell()
        self.assertContains(self.sell(), "Dit hoort al bij een verkoop: V1, B1")

    def test_instrument_of_somebody_else(self):
        collection = Collection.objects.create(name="Consignment", is_ours=False)
        asset = self.create_asset("C1", collection=collection, owner_name="J. Owner")
        self.sell(assets=[asset.pk], asset_price=["500"])
        page = self.client.get(Sale.objects.get().get_absolute_url())
        self.assertContains(page, "C1 is van J. Owner.")
        self.assertNotContains(page, "21% btw")

    def test_list(self):
        self.sell()
        sale = Sale.objects.get()
        url = self.url("sales")
        for params, expected in (
            ({}, [sale]),
            ({"q": "clara v1"}, [sale]),
            ({"q": "robert"}, []),
            ({"state": "finished"}, []),
        ):
            sales = self.client.get(url, params).context["sales"]
            self.assertEqual(list(sales), expected)
        self.client.post(sale.get_absolute_url(), {"action": "paid"})
        self.client.post(sale.get_absolute_url(), {"action": "finish"})
        sales = self.client.get(url, {"state": "finished"}).context["sales"]
        self.assertEqual(list(sales), [sale])
        self.client.post(sale.get_absolute_url(), {"action": "reopen"})
        self.assertEqual(self.client.get(url).context["state"], "open")
        self.client.post(self.url("customer_mode"))
        self.assertRedirects(self.client.get(url), self.url("list"))

    def test_listing_price_is_not_for_customers(self):
        url = self.url("autocomplete")
        suggestion = self.client.get(url, {"q": "V1"}).json()[0]
        self.assertEqual(suggestion["price"], "1210.00")
        self.client.post(self.url("customer_mode"))
        for suggestion in self.client.get(url, {"q": "V1"}).json():
            self.assertIsNone(suggestion["price"])
