from django.conf import settings
from django.db import models, transaction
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
    language = models.CharField(
        max_length=10,
        choices=settings.LANGUAGES,
        blank=True,
        verbose_name=_("language"),
        help_text=_("In which the customer filled in the form."),
    )
    registration_key = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name=_("registration key"),
        help_text=_("The same for a form that is sent twice on a day."),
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
        with transaction.atomic():
            self.contact.save()
            self.push_contact(list(self.changed_details))
            self.changed_details = {}
            self.save()

    def reject_changed_details(self):
        self.changed_details = {}
        self.save()

    def push_contact(self, *args):
        try:
            self.contact.push_to_moneybird(*args)
        except MoneybirdNotConfiguredError:
            # Allow Moneybird to be disabled in development
            if not settings.DEBUG:
                raise

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        if not self.ticket_type:
            self.ticket_type = get_customer_ticket_type()

        if self.contact and self.contact.moneybird_id is None:
            self.push_contact()

        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    class Meta:
        verbose_name = _("new customer")
        verbose_name_plural = _("new customers")
