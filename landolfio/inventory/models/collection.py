from django.db import models
from django.utils.translation import gettext_lazy as _


class Ownership(models.TextChoices):
    BUSINESS = "business", _("Business")
    PRIVATE = "private", _("Private")
    OTHERS = "others", _("Of others")


class Collection(models.Model):
    name = models.CharField(verbose_name=_("name"), max_length=200, unique=True)
    commerce = models.BooleanField(verbose_name=_("commerce"), default=True)
    is_ours = models.BooleanField(
        verbose_name=_("our property"),
        default=True,
        help_text=_(
            "Turn this off for instruments of somebody else, such as in consignment"
        ),
    )
    order = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name=_("order")
    )

    def __str__(self):
        return self.name

    @property
    def ownership(self):
        """Whose the instruments are; only those of the business are on Moneybird."""
        if not self.is_ours:
            return Ownership.OTHERS
        return Ownership.BUSINESS if self.commerce else Ownership.PRIVATE

    class Meta:
        verbose_name = _("collection")
        verbose_name_plural = _("collections")
        ordering = ["order", "pk"]
