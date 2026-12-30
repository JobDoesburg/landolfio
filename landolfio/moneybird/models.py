from django.db import models
from django.utils.translation import gettext_lazy as _

from moneybird.settings import settings


class MoneybirdResourceModel(models.Model):
    """A copy of something on Moneybird."""

    moneybird_id = models.PositiveBigIntegerField(
        verbose_name=_("Moneybird ID"),
        null=True,
        blank=True,
        unique=True,
    )

    class Meta:
        abstract = True

    def get_moneybird_path(self):
        raise NotImplementedError

    @property
    def moneybird_url(self):
        path = self.get_moneybird_path() if self.moneybird_id else None
        if path is None:
            return None
        return f"https://moneybird.com/{settings.MONEYBIRD_ADMINISTRATION_ID}/{path}"
