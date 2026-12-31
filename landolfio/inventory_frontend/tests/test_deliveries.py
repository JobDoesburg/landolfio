from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from inventory.models.asset import Asset
from inventory.models.category import Size
from inventory.models.purchase import AssetPeriod, Purchase, PurchaseItem
from inventory_frontend.purchases import describe_purchase
from inventory_frontend.tests.test_purchases import PurchaseTestCase


class PaymentTest(PurchaseTestCase):
    def test_foreign_price_is_only_known_after_payment(self):
        purchase = self.create_purchase(
            ["300", "100"], currency="USD", vat="none", extra_costs=Decimal("40")
        )
        self.assertEqual(self.get_costs(purchase), [])
        page = self.client.get(purchase.get_absolute_url())
        self.assertContains(page, "wanneer dit betaald is")
        self.assertContains(page, "$440,00")
        self.assertNotContains(page, "aankoopwaarde €")
        data = {
            "action": "invoice",
            "vat": "none",
            "extra_costs": "40",
            **{f"price-{item.pk}": item.price for item in purchase.items.all()},
        }
        url = purchase.get_absolute_url()
        self.client.post(url, data | {"paid_on": "2026-05-02"})
        page = self.client.get(url)
        self.assertContains(page, "nog niet bekend hoeveel euro")
        self.client.post(url, data | {"paid_on": "2026-05-02", "paid_amount": "396"})
        purchase = Purchase.objects.get()
        self.assertEqual(self.get_costs(purchase), [Decimal("297"), Decimal("99")])
        self.assertContains(self.client.get(url), "$1 was dus €0,9000")

    def test_vat_in_a_foreign_price(self):
        cases = (
            ("included", "1.21", "100"),
            ("excluded", "1", "100"),
            ("none", "1.21", "121"),
        )
        for vat, rate, cost in cases:
            with self.subTest(vat):
                purchase = self.create_purchase(
                    ["100"], currency="GBP", vat=vat, paid_amount=Decimal("121")
                )
                self.assertEqual(purchase.exchange_rate, Decimal(rate))
                self.assertEqual(self.get_costs(purchase), [Decimal(cost)])

    def test_price_for_a_line_together(self):
        self.client.post(
            self.url("purchase_create"),
            self.get_lines(
                (3, self.violins.pk, "", "", "100", "together"),
                extra_costs="12.10",
                paid_on="2026-05-01",
            ),
        )
        purchase = Purchase.objects.get()
        prices = [item.price for item in purchase.items.all()]
        self.assertEqual(sum(prices), Decimal("100"))
        self.assertLessEqual(max(prices) - min(prices), Decimal("0.01"))
        self.assertEqual(purchase.total, Decimal("112.10"))
        self.assertEqual(purchase.paid_on, date(2026, 5, 1))


class DifferentDeliveryTest(PurchaseTestCase):
    def test_something_else_than_ordered(self):
        purchase = self.create_purchase(["100"])
        item = purchase.items.get()
        self.receive(
            purchase,
            {item: "c1"},
            **{f"item-{item.pk}-category": self.cellos.pk, f"item-{item.pk}-size": ""},
        )
        self.assertEqual(Asset.objects.get(name="C1").category, self.cellos)
        item.refresh_from_db()
        self.assertEqual(item.ordered_as, "violin 4/4")

    def test_not_known_what_was_ordered(self):
        self.client.post(
            self.url("purchase_create"),
            self.get_lines((2, "", "", "Box of bows", "")),
        )
        purchase = Purchase.objects.get()
        first, second = purchase.items.all()
        response = self.receive(purchase, {first: "V1"})
        self.assertContains(response, "Kies eerst wat het is.")
        self.assertFalse(Asset.objects.exists())
        self.receive(purchase, **{f"item-{first.pk}-category": self.violins.pk})
        asset = Asset.objects.get()
        self.assertEqual((asset.name, asset.description), ("V1", "Box of bows"))
        second.refresh_from_db()
        self.assertTrue(second.is_awaited)

    def test_not_coming(self):
        purchase = self.create_purchase(["100", "100", "50"], kind="private")
        first, second, third = purchase.items.all()
        self.receive(purchase, {third: "V3"}, action=f"cancel_unpaid:{first.pk}")
        purchase = Purchase.objects.get()
        self.assertEqual(self.get_costs(purchase), [Decimal("100"), Decimal("50")])
        third.refresh_from_db()
        self.assertEqual(third.number, "V3")
        self.receive(purchase, action=f"cancel_paid:{second.pk}")
        purchase = Purchase.objects.get()
        self.assertEqual(self.get_costs(purchase), [Decimal("150")])
        self.assertContains(
            self.client.get(purchase.get_absolute_url()), "komt niet, wel betaald"
        )
        self.receive(purchase, action="receive")
        self.assertEqual(Asset.objects.get().purchase_value_asset, Decimal("150"))
        self.assertEqual(describe_purchase(Purchase.objects.get()).awaited, [])
        self.client.post(
            purchase.get_absolute_url(), {"action": f"restore:{second.pk}"}
        )
        self.assertEqual(Asset.objects.get().purchase_value_asset, Decimal("50"))

    def test_only_what_is_awaited_can_be_cancelled(self):
        purchase = self.create_purchase(["100"])
        item = purchase.items.get()
        self.receive(purchase, {item: "V1"})
        for pk in (item.pk, "", "x"):
            response = self.receive(purchase, action=f"cancel_paid:{pk}")
            self.assertEqual(response.status_code, 404)

    def test_more_than_ordered(self):
        purchase = self.create_purchase(["100"])
        ordered = purchase.items.get()
        line = {
            "quantity": "2",
            "category": self.cellos.pk,
            "size": "",
            "description": "Free",
            "price": "0",
            "price_for": "each",
        }
        self.receive(purchase, {ordered: "V1"}, action="add_item", **line)
        ordered.refresh_from_db()
        self.assertEqual(ordered.number, "V1")
        extra = purchase.items.filter(is_extra=True)
        self.assertEqual([i.category for i in extra], [self.cellos] * 2)
        self.assertFalse(Asset.objects.exists())
        response = self.receive(purchase, action="add_item", **line | {"price": "-1"})
        self.assertTrue(response.context["extra_line"].errors)
        self.receive(purchase, action=f"cancel_unpaid:{extra[0].pk}")
        self.assertEqual(purchase.items.count(), 2)

    def test_delivered_without_an_order(self):
        purchase = self.create_purchase(["100"])
        page = self.client.get(self.url("purchase_delivery"))
        self.assertContains(page, purchase.get_absolute_url() + "#receive")
        url = self.url("purchase_create") + "?delivered"
        self.assertContains(self.client.get(url), "Wat is er binnengekomen?")
        lines = self.get_lines((1, self.violins.pk, "", "", ""))
        response = self.client.post(url, lines | {"supplier": ""})
        purchase = Purchase.objects.first()
        self.assertEqual(response["Location"], purchase.get_absolute_url() + "#receive")
        page = self.client.get(purchase.get_absolute_url())
        self.assertContains(page, "Leverancier onbekend")
        self.assertContains(page, "1 instrument heeft nog geen prijs")
        response = self.client.post(
            self.url("purchase_create"), lines | {"supplier": ""}
        )
        self.assertTrue(response.context["form"].errors["supplier"])


class SuggestionTest(PurchaseTestCase):
    def create_series(self, *names, **kwargs):
        for days, name in enumerate(names):
            asset = self.create_asset(name, size=self.size, **kwargs)
            Asset.objects.filter(pk=asset.pk).update(
                created_at=timezone.now() - timedelta(days=len(names) - days)
            )

    def suggest(self, **params):
        params = {
            "category": self.violins.pk,
            "size": self.size.pk,
            "collection": self.collection.pk,
        } | params
        response = self.client.get(self.url("suggested_numbers"), params)
        return [item["number"] for item in response.json()]

    def test_every_series_continues(self):
        self.create_series(
            "44V300", "S80", "44V527", "S81", "44V528", "Odd 7", "44V100"
        )
        self.create_asset("44V529", category=self.cellos)
        self.assertEqual(self.suggest(), ["44V530", "S82"])
        self.assertEqual(self.suggest(category="", size="x"), [])

    def test_kind_is_enough(self):
        self.create_series("44V527", "44V528", "44V529")
        small = Size.objects.create(name="3/4")
        for name in ("34V31", "34V32"):
            self.create_asset(name, size=small)
        self.assertEqual(self.suggest(size="", collection=""), ["44V530", "34V33"])
        self.assertEqual(self.suggest(size=small.pk), ["34V33"])

    def test_purchase_suggests_and_skips_drafts(self):
        self.create_series("V1", "V2")
        other = self.create_purchase(["1"])
        self.receive(other, {other.items.get(): "V3"}, action="save_draft")
        purchase = self.create_purchase(["1", "1"])
        page = self.client.get(purchase.get_absolute_url())
        self.assertContains(page, 'data-suggestion="V4"', count=1)
        self.assertEqual(self.suggest(), ["V4"])


class TrialTest(PurchaseTestCase):
    trial_features = ("purchase",)

    def test_nothing_changes(self):
        sold = self.create_asset("V1", "sold", moneybird_asset_id=5)
        before = Asset.objects.values().get()
        page = self.client.get(self.url("detail", sold.pk))
        self.assertNotContains(page, "Teruggekocht")
        response = self.client.post(
            self.url("purchase_create"),
            self.get_lines((1, self.violins.pk, "", "", "10"), numbers="V1"),
            follow=True,
        )
        self.assertContains(response, "Dit is een proefversie.")
        purchase = Purchase.objects.get()
        self.assertTrue(purchase.is_trial)
        new, existing = purchase.items.all()
        response = self.receive(purchase, {new: "V2"}, [existing])
        self.assertRedirects(response, purchase.get_absolute_url())
        self.client.post(
            purchase.get_absolute_url(),
            {"action": "invoice", f"price-{existing.pk}": "99"},
        )
        self.assertEqual(Asset.objects.values().get(), before)
        self.assertEqual(sold.status_changes.count(), 1)
        self.assertFalse(AssetPeriod.objects.exists())
        page = self.client.get(purchase.get_absolute_url())
        self.assertContains(page, "V2")
        self.assertContains(page, "Zo komt het in Moneybird")
        self.assertNotContains(page, "Nog te doen in Moneybird")
        page = self.client.get(self.url("detail", sold.pk))
        self.assertNotContains(page, purchase.get_absolute_url())
        self.assertNotIn(
            "purchase_counts", self.client.get(self.url("dashboard")).context
        )
        self.client.post(purchase.get_absolute_url(), {"action": "delete"})
        self.assertFalse(Purchase.objects.exists())
        self.assertEqual(Asset.objects.values().get(), before)

    def test_practice_does_not_influence_real_numbers(self):
        for name in ("V1", "V2"):
            self.create_asset(name)
        purchase = self.create_purchase()
        PurchaseItem.objects.create(
            purchase=purchase, category=self.violins, number="V3"
        )
        response = self.client.get(
            self.url("suggested_numbers"), {"category": self.violins.pk}
        )
        self.assertEqual([item["number"] for item in response.json()], ["V3"])

    def test_practice_is_gone_after_the_trial(self):
        asset = self.create_asset("V1", "to_be_delivered")
        purchase = self.create_purchase()
        PurchaseItem.objects.create(
            purchase=purchase, category=self.violins, asset=asset
        )
        with self.settings(TRIAL_FEATURES=[]):
            page = self.client.get(self.url("purchases"))
            self.assertEqual(page.context["purchases"], [])
            self.assertContains(page, 'value="V1"')
            response = self.client.get(purchase.get_absolute_url())
            self.assertEqual(response.status_code, 404)
