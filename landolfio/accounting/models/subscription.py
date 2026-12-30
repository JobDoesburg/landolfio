from django.db import models
from django.utils.dateparse import parse_date
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact, ContactResourceType
from moneybird.models import MoneybirdResourceModel
from moneybird.resource_types import MoneybirdResourceType


class Subscription(MoneybirdResourceModel):
    start_date = models.DateField(null=True, verbose_name=_("start date"))
    end_date = models.DateField(null=True, verbose_name=_("end date"))
    cancelled_at = models.DateField(null=True, verbose_name=_("cancelled at"))
    reference = models.CharField(
        verbose_name=_("reference"), max_length=255, null=False, blank=False
    )
    contact = models.ForeignKey(
        Contact,
        null=True,
        on_delete=models.SET_NULL,
        verbose_name=_("contact"),
        related_name="subscriptions",
    )

    def __str__(self):
        return f"{self.reference} {_('for')} {self.contact}"

    def get_moneybird_path(self):
        if not self.contact or not self.contact.moneybird_id:
            return None
        return f"contacts/{self.contact.moneybird_id}/subscriptions/{self.moneybird_id}"

    class Meta:
        verbose_name = _("subscription")
        verbose_name_plural = _("subscriptions")
        ordering = ("-start_date",)


class SubscriptionResourceType(MoneybirdResourceType):
    entity_type = "Subscription"
    api_path = "subscriptions"
    model = Subscription

    @classmethod
    def get_model_kwargs(cls, data):
        return {
            "reference": data["reference"] or "",
            "contact": ContactResourceType.get_or_fetch(data["contact_id"]),
        } | {
            name: parse_date(data[name]) if data.get(name) else None
            for name in ("start_date", "end_date", "cancelled_at")
        }
