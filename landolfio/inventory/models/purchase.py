import os
from decimal import ROUND_HALF_UP, Decimal

import shortuuid
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import CASCADE, PROTECT, SET_NULL
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from inventory.models.asset import Asset, DisposalReasons, get_disposal_reason
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.transaction import Transaction
from inventory.moneybird import MoneybirdAssetService
from moneybird.administration import Administration

VAT_RATE = Decimal("0.21")
CENT = Decimal("0.01")


def purchase_documents_directory_path(instance, filename):
    name, extension = os.path.splitext(filename)
    return f"inventory/purchases/{instance.purchase_id}/{name[:80]}-{shortuuid.random(length=8)}{extension.lower()}"


def round_to_cents(amount):
    return amount.quantize(CENT, ROUND_HALF_UP)


def divide(total, weights):
    """
    Divide an amount in proportion to the weights, or equally if they are all zero.

    Rounding differences are spread, so the parts together are exactly the total.
    """
    if not any(weights.values()):
        weights = dict.fromkeys(weights, Decimal(1))
    all_weights = sum(weights.values())
    parts, seen, spent = {}, Decimal(0), Decimal(0)
    for key, weight in weights.items():
        seen += weight
        until = round_to_cents(total * seen / all_weights)
        parts[key] = until - spent
        spent = until
    return parts


class PurchaseKinds(models.TextChoices):
    VAT = "vat", _("Shop or supplier")
    MARGIN = "margin", _("Margin scheme (used goods)")
    PRIVATE = "private", _("Private person")


class PriceVat(models.TextChoices):
    INCLUDED = "included", _("Including 21% VAT")
    EXCLUDED = "excluded", _("Excluding 21% VAT")
    NONE = "none", _("No Dutch VAT")


class Currencies(models.TextChoices):
    EUR = "EUR", _("euro (€)")
    USD = "USD", _("US dollar ($)")
    GBP = "GBP", _("British pound (£)")
    CHF = "CHF", _("Swiss franc (CHF)")
    CNY = "CNY", _("Chinese yuan (CN¥)")
    JPY = "JPY", _("Japanese yen (JP¥)")
    CZK = "CZK", _("Czech koruna (Kč)")
    PLN = "PLN", _("Polish zloty (zł)")
    DKK = "DKK", _("Danish krone (DKK)")
    SEK = "SEK", _("Swedish krona (SEK)")


CURRENCY_SYMBOLS = {
    "EUR": "€",
    "USD": "$",
    "GBP": "£",
    "CHF": "CHF",
    "CNY": "CN¥",
    "JPY": "JP¥",
    "CZK": "Kč",
    "PLN": "zł",
    "DKK": "DKK",
    "SEK": "SEK",
}


class Purchase(Transaction):
    """One order at one supplier, usually of several instruments."""

    supplier = models.CharField(max_length=255, blank=True, verbose_name=_("supplier"))
    kind = models.CharField(
        max_length=10,
        choices=PurchaseKinds.choices,
        default=PurchaseKinds.VAT,
        verbose_name=_("kind of supplier"),
    )
    collection = models.ForeignKey(
        Collection, on_delete=PROTECT, verbose_name=_("collection")
    )
    ordered_on = models.DateField(default=timezone.localdate, verbose_name=_("date"))
    url = models.URLField(max_length=1000, blank=True, verbose_name=_("link"))
    invoice_number = models.CharField(
        max_length=100, blank=True, verbose_name=_("invoice number")
    )
    invoice_date = models.DateField(
        null=True, blank=True, verbose_name=_("invoice date")
    )
    extra_costs = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_("shipping and other costs"),
    )
    vat = models.CharField(
        max_length=10,
        choices=PriceVat.choices,
        default=PriceVat.INCLUDED,
        verbose_name=_("VAT in the prices"),
    )
    customs_costs = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_("import duties and customs clearance, in euros"),
    )
    import_vat = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_("VAT on the import, in euros"),
    )
    currency = models.CharField(
        max_length=3,
        choices=Currencies.choices,
        default=Currencies.EUR,
        verbose_name=_("currency"),
    )
    paid_amount = models.DecimalField(
        null=True,
        blank=True,
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        verbose_name=_("paid from the bank account, in euros"),
    )

    class Meta:
        verbose_name = _("purchase")
        verbose_name_plural = _("purchases")
        ordering = ["-ordered_on", "-pk"]

    def __str__(self):
        return f"{self.title} ({self.ordered_on:%d-%m-%Y})"

    def get_absolute_url(self):
        return reverse("inventory_frontend:purchase_detail", args=[self.pk])

    @property
    def title(self):
        return self.supplier or gettext("Unknown supplier")

    @property
    def is_margin(self):
        return self.kind != PurchaseKinds.VAT

    @property
    def is_foreign(self):
        return self.currency != Currencies.EUR

    @property
    def price_vat(self):
        """The VAT in the prices, which is only a question for a supplier with VAT."""
        return "" if self.is_margin else self.vat

    @property
    def has_vat(self):
        return self.price_vat in (PriceVat.INCLUDED, PriceVat.EXCLUDED)

    @property
    def gets_vat_back(self):
        """Not for a private collection, there the VAT is a part of what it cost."""
        return self.collection.commerce

    @property
    def currency_symbol(self):
        return CURRENCY_SYMBOLS[self.currency]

    @property
    def total(self):
        """The prices and the extra costs together, as far as they are known."""
        prices = [i.price for i in self.items.all() if i.price is not None]
        return sum(prices, self.extra_costs)

    @property
    def added_vat(self):
        """The VAT that the supplier adds to the prices."""
        if self.price_vat != PriceVat.EXCLUDED:
            return Decimal(0)
        return round_to_cents(self.total * VAT_RATE)

    @property
    def invoice_total(self):
        """What has to be paid to the supplier."""
        return self.total + self.added_vat

    @property
    def euro_total(self):
        """What the supplier got, or None if only the foreign price is known."""
        return self.paid_amount if self.is_foreign else self.invoice_total

    @property
    def exchange_rate(self):
        """How many euros one unit of the foreign currency turned out to cost."""
        if not self.is_foreign or self.paid_amount is None or not self.invoice_total:
            return None
        return self.paid_amount / self.invoice_total

    def divide_over_items(self, total, customs=0):
        """
        Every item with its share of an amount, or nothing if that is not known yet.

        Extra costs, and what was paid for items that never came, are part of the
        shares of the other items.
        """
        items = [item for item in self.items.all() if not item.is_cancelled]
        priced = {item.pk: item.price for item in items if item.price is not None}
        is_total_complete = len(priced) == len(items)
        has_other_costs = customs or self.total != sum(priced.values())
        if not priced or total is None:
            return {}
        if not is_total_complete and (has_other_costs or self.is_foreign):
            return {}
        return divide(total + customs, priced)

    def get_costs(self):
        """The purchase value of every item in euros, without VAT if we get that back."""
        total, customs = self.euro_total, self.customs_costs
        if not self.gets_vat_back:
            customs += self.import_vat
        elif self.has_vat and total is not None:
            total = round_to_cents(total / (1 + VAT_RATE))
        return self.divide_over_items(total, customs)


class AssetPeriod(models.Model):
    """An earlier period in which an asset was ours, before it was bought back."""

    asset = models.ForeignKey(
        Asset,
        on_delete=CASCADE,
        related_name="earlier_periods",
        verbose_name=_("asset"),
    )
    started_on = models.DateField(null=True, blank=True, verbose_name=_("start date"))
    ended_on = models.DateField(null=True, blank=True, verbose_name=_("end date"))
    purchase_value = models.DecimalField(
        null=True,
        blank=True,
        max_digits=10,
        decimal_places=2,
        verbose_name=_("purchase value"),
    )
    current_value = models.DecimalField(
        null=True,
        blank=True,
        max_digits=10,
        decimal_places=2,
        verbose_name=_("current value"),
    )
    is_margin_asset = models.BooleanField(default=False, verbose_name=_("is margin"))
    disposal = models.CharField(
        max_length=20,
        choices=DisposalReasons.choices,
        blank=True,
        null=True,
        verbose_name=_("disposal status"),
    )
    moneybird_asset_id = models.BigIntegerField(
        null=True, blank=True, unique=True, verbose_name=_("Moneybird asset ID")
    )
    moneybird_data = models.JSONField(
        null=True, blank=True, verbose_name=_("Moneybird data")
    )

    class Meta:
        verbose_name = _("earlier period")
        verbose_name_plural = _("earlier periods")
        ordering = ["-ended_on", "-pk"]

    def __str__(self):
        return f"{self.asset} ({self.started_on or '?'} – {self.ended_on or '?'})"

    @property
    def moneybird_url(self):
        administration_id = getattr(settings, "MONEYBIRD_ADMINISTRATION_ID", None)
        if self.moneybird_asset_id and administration_id:
            return f"https://moneybird.com/{administration_id}/assets/{self.moneybird_asset_id}"
        return None

    @property
    def is_open_on_moneybird(self):
        return bool(self.moneybird_asset_id) and not self.disposal

    def fetch_from_moneybird(self):
        """Take over what Moneybird knows now about the old asset."""
        service = MoneybirdAssetService()
        try:
            data = service.get_asset_financial_info(self.moneybird_asset_id)
        except Administration.NotFound:
            self.moneybird_asset_id = None
            self.moneybird_data = None
            self.current_value = None
            self.save()
            return
        self.moneybird_data = data
        self.purchase_value = data.get("purchase_value", self.purchase_value)
        self.current_value = data.get("current_value", self.current_value)
        self.disposal = get_disposal_reason(data)
        self.save()


class PurchaseItem(models.Model):
    """One instrument that was purchased, which gets its asset when it is delivered."""

    purchase = models.ForeignKey(
        Purchase, on_delete=CASCADE, related_name="items", verbose_name=_("purchase")
    )
    category = models.ForeignKey(
        Category, null=True, on_delete=PROTECT, verbose_name=_("category")
    )
    size = models.ForeignKey(
        Size, null=True, blank=True, on_delete=PROTECT, verbose_name=_("size")
    )
    description = models.CharField(
        max_length=255, blank=True, verbose_name=_("description")
    )
    price = models.DecimalField(
        null=True,
        blank=True,
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        verbose_name=_("price"),
    )
    asset = models.ForeignKey(
        Asset,
        null=True,
        blank=True,
        on_delete=SET_NULL,
        related_name="purchase_items",
        verbose_name=_("asset"),
    )
    earlier_period = models.ForeignKey(
        AssetPeriod,
        null=True,
        blank=True,
        on_delete=SET_NULL,
        related_name="purchase_items",
        verbose_name=_("earlier period"),
    )
    number = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("number"),
        help_text=_("The number that the instrument gets when it is delivered"),
    )
    delivered_on = models.DateField(
        null=True, blank=True, verbose_name=_("delivered on")
    )
    ordered_as = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("ordered as"),
        help_text=_("What was ordered, if something else was delivered"),
    )
    is_extra = models.BooleanField(
        default=False, verbose_name=_("delivered without being ordered")
    )
    is_cancelled = models.BooleanField(default=False, verbose_name=_("is not coming"))
    moneybird_detail_id = models.BigIntegerField(
        null=True, blank=True, verbose_name=_("Moneybird invoice line ID")
    )

    class Meta:
        verbose_name = _("purchased instrument")
        verbose_name_plural = _("purchased instruments")
        ordering = ["pk"]

    def __str__(self):
        return " ".join(
            str(part)
            for part in (
                self.category.name_singular if self.category else "",
                self.size or "",
                self.description,
            )
            if part
        )

    @property
    def is_awaited(self):
        return self.delivered_on is None and not self.is_cancelled

    @property
    def label(self):
        """The number of the instrument, if it has one already."""
        if self.asset:
            return self.asset.name
        return self.number if self.delivered_on else ""


class PurchaseDocument(models.Model):
    """The invoice, receipt or purchase statement of a purchase."""

    purchase = models.ForeignKey(
        Purchase,
        on_delete=CASCADE,
        related_name="documents",
        verbose_name=_("purchase"),
    )
    file = models.FileField(
        upload_to=purchase_documents_directory_path,
        max_length=255,
        verbose_name=_("file"),
    )
    name = models.CharField(max_length=255, verbose_name=_("name"))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("created at"))

    class Meta:
        verbose_name = _("purchase document")
        verbose_name_plural = _("purchase documents")
        ordering = ["pk"]

    def __str__(self):
        return self.name

    def delete(self, using=None, keep_parents=False):
        storage, name = self.file.storage, self.file.name
        result = super().delete(using, keep_parents)
        storage.delete(name)
        return result
