from django.db import models
from django.utils.translation import gettext_lazy as _


class Invoice(models.Model):
    """What we need to know about a sales invoice on Moneybird to follow deposits."""

    moneybird_id = models.PositiveBigIntegerField(
        verbose_name=_("Moneybird ID"), unique=True
    )
    version = models.PositiveBigIntegerField(verbose_name=_("version"))
    # Not a foreign key, so that an invoice does not keep a contact that is gone
    contact_moneybird_id = models.PositiveBigIntegerField(
        verbose_name=_("contact"), db_index=True
    )
    date = models.DateField(verbose_name=_("date"), null=True)
    deposit = models.DecimalField(
        verbose_name=_("deposit"), max_digits=10, decimal_places=2
    )
    unpaid = models.DecimalField(
        verbose_name=_("unpaid"), max_digits=10, decimal_places=2
    )

    def __str__(self):
        return str(self.moneybird_id)

    class Meta:
        verbose_name = _("invoice")
        verbose_name_plural = _("invoices")
        ordering = ("-date",)
