from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import CASCADE, SET_NULL
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from inventory.models.asset import Asset
from inventory.models.purchase import Purchase
from inventory.models.transaction import Transaction


class PaymentMethods(models.TextChoices):
    CARD = "card", _("By card")
    CASH = "cash", _("In cash")
    TRANSFER = "transfer", _("On invoice")


class Sale(Transaction):
    """What one customer buys at once, possibly with something that they trade in."""

    customer = models.CharField(max_length=255, verbose_name=_("customer"))
    email = models.EmailField(blank=True, verbose_name=_("email"))
    sold_on = models.DateField(default=timezone.localdate, verbose_name=_("sold on"))
    payment_method = models.CharField(
        max_length=10,
        choices=PaymentMethods.choices,
        default=PaymentMethods.CARD,
        verbose_name=_("payment"),
    )
    send_invoice = models.BooleanField(
        default=False, verbose_name=_("send the invoice right away")
    )
    trade_in = models.OneToOneField(
        Purchase,
        null=True,
        blank=True,
        on_delete=SET_NULL,
        related_name="sale",
        verbose_name=_("trade-in"),
    )

    class Meta:
        verbose_name = _("sale")
        verbose_name_plural = _("sales")
        ordering = ["-sold_on", "-pk"]

    def __str__(self):
        return f"{self.customer} ({self.sold_on:%d-%m-%Y})"

    def get_absolute_url(self):
        return reverse("inventory_frontend:sale_detail", args=[self.pk])

    @property
    def total(self):
        return sum((item.price for item in self.items.all()), Decimal(0))

    @property
    def trade_in_total(self):
        items = self.trade_in.items.all() if self.trade_in else []
        return sum(
            (item.price or 0 for item in items if not item.is_cancelled), Decimal(0)
        )

    @property
    def to_pay(self):
        """What the customer has to pay, or gets back if it is below zero."""
        return self.total - self.trade_in_total


class SaleItem(models.Model):
    """An instrument that is sold, or something without a number such as a case."""

    sale = models.ForeignKey(
        Sale, on_delete=CASCADE, related_name="items", verbose_name=_("sale")
    )
    asset = models.ForeignKey(
        Asset,
        null=True,
        blank=True,
        on_delete=SET_NULL,
        related_name="sale_items",
        verbose_name=_("asset"),
    )
    description = models.CharField(max_length=255, verbose_name=_("description"))
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        verbose_name=_("price"),
    )
    is_margin = models.BooleanField(default=False, verbose_name=_("is margin"))

    class Meta:
        verbose_name = _("sold instrument")
        verbose_name_plural = _("sold instruments")
        ordering = ["pk"]

    def __str__(self):
        return self.description
