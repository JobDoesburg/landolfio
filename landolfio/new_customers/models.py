from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from accounting.models import Contact
from moneybird.administration import MoneybirdNotConfiguredError
from tickets.models import Ticket, TicketType


def get_customer_ticket_type():
    return TicketType.objects.get_or_create(name="Nieuwe klant", code_defined=True)[0]


class NewCustomer(Ticket):
    wants_sepa_mandate = models.BooleanField(
        default=True, verbose_name=_("Wants SEPA mandate")
    )
    sepa_mandate_sent = models.BooleanField(
        default=False, verbose_name=_("SEPA mandate request was sent")
    )
    changed_details = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("changed contact details"),
        help_text=_("Filled in by a customer that was already known."),
    )

    @property
    def changes(self):
        """The changed contact details, next to what we know now."""
        return [
            {
                "label": Contact._meta.get_field(field).verbose_name,
                "old": str(getattr(self.contact, field) or ""),
                "new": value,
            }
            for field, value in self.changed_details.items()
        ]

    def accept_changed_details(self):
        """Take over the changed details, also on Moneybird."""
        for field, value in self.changed_details.items():
            setattr(self.contact, field, value)
        self.contact.save()
        self.changed_details = {}
        self.save()

    def reject_changed_details(self):
        self.changed_details = {}
        self.save()

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        if not self.ticket_type:
            self.ticket_type = get_customer_ticket_type()

        try:
            if self.contact and not self.contact.is_synced_with_moneybird:
                self.contact.push_to_moneybird()
        except MoneybirdNotConfiguredError as e:
            # Allow Moneybird to be disabled in development
            if not settings.DEBUG:
                raise e

        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    class Meta:
        verbose_name = _("new customer")
        verbose_name_plural = _("new customers")
