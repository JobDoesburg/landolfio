from datetime import date
from decimal import Decimal

from django.test import TestCase

from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.models.purchase import Purchase
from inventory.moneybird_invoices import build_purchase_invoice


class PurchaseInvoiceTest(TestCase):
    def setUp(self):
        self.purchase = Purchase.objects.create(
            supplier="Shop",
            collection=Collection.objects.create(name="Main"),
            currency="USD",
            vat="none",
            ordered_on=date(2026, 5, 1),
            extra_costs=Decimal("40"),
        )
        category = Category.objects.create(name="Violins", name_singular="violin")
        for price in ("300", "100"):
            self.purchase.items.create(category=category, price=Decimal(price))

    def test_every_instrument_has_its_own_line(self):
        invoice = build_purchase_invoice(self.purchase)
        prices = [line["price"] for line in invoice["details"]]
        self.assertEqual(prices, ["330.00", "110.00"])
        self.assertEqual(invoice["currency"], "USD")
        self.assertEqual(invoice["date"], "2026-05-01")

    def test_vat_is_the_same_as_on_the_invoice(self):
        cases = (("included", True, "21%"), ("excluded", False, "21%"))
        for vat, is_included, tax in (*cases, ("none", False, "")):
            with self.subTest(vat):
                self.purchase.vat = vat
                invoice = build_purchase_invoice(self.purchase)
                self.assertEqual(invoice["prices_are_incl_tax"], is_included)
                self.assertEqual(invoice["details"][0]["tax"], tax)
