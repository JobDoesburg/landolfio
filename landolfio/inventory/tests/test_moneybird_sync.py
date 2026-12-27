from datetime import date
from decimal import Decimal

from django.test import TestCase

from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.models.purchase import Purchase
from inventory.moneybird_sync import (
    build_purchase_invoice,
    compare,
    read_payment,
    summarize,
    take_over,
)


class PurchaseSyncTest(TestCase):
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
        for number, price in enumerate(("300", "100"), start=1):
            self.purchase.items.create(
                category=category, price=Decimal(price), moneybird_detail_id=number
            )

    def get_summary(self):
        return summarize(build_purchase_invoice(Purchase.objects.get()))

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

    def test_change_on_one_side_goes_to_the_other(self):
        agreed = self.get_summary()
        self.purchase.invoice_number = "F1"
        self.purchase.save()
        theirs = agreed | {"price-2": "120.00"}
        to_moneybird, from_moneybird = compare(agreed, self.get_summary(), theirs)
        self.assertEqual(to_moneybird, {"reference": "F1"})
        self.assertEqual(from_moneybird, {"price-2": "120.00"})
        take_over(self.purchase, from_moneybird)
        ours, theirs = self.get_summary(), theirs | to_moneybird
        self.assertEqual(compare(theirs, ours, theirs), ({}, {}))

    def test_moneybird_wins_if_both_sides_changed(self):
        agreed = self.get_summary()
        ours = agreed | {"reference": "Ours"}
        theirs = agreed | {"reference": "Theirs"}
        expected = ({}, {"reference": "Theirs"})
        self.assertEqual(compare(agreed, ours, theirs), expected)
        self.assertEqual(compare(None, ours, theirs), expected)

    def test_payment_in_euros_comes_from_the_bank(self):
        document = {"state": "open", "payments": []}
        self.assertIsNone(read_payment(document))
        document = {
            "state": "paid",
            "payments": [
                {"payment_date": "2026-05-02", "price": "340", "price_base": "306.10"},
                {"payment_date": "2026-05-04", "price": "100", "price_base": "89.90"},
            ],
        }
        self.assertEqual(self.purchase.get_costs(), {})
        take_over(self.purchase, {}, read_payment(document))
        purchase = Purchase.objects.get()
        self.assertEqual(purchase.paid_on, date(2026, 5, 4))
        self.assertEqual(
            list(purchase.get_costs().values()), [Decimal("297"), Decimal("99")]
        )
