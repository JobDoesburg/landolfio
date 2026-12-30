import logging
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.utils.translation import gettext_lazy as _
from django_countries.fields import CountryField
from localflavor.generic.countries.sepa import IBAN_SEPA_COUNTRIES
from localflavor.generic.models import BICField, IBANField

from moneybird.administration import get_moneybird_administration
from moneybird.models import MoneybirdResourceModel
from moneybird.resource_types import MoneybirdResourceType

# The details that are sent to Moneybird, and what they are called there
MONEYBIRD_FIELDS = {
    "company_name": ["company_name"],
    "first_name": ["firstname"],
    "last_name": ["lastname"],
    "address_1": ["address1"],
    "address_2": ["address2"],
    "zip_code": ["zipcode"],
    "city": ["city"],
    "country": ["country"],
    "phone": ["phone"],
    "email": ["send_invoices_to_email", "send_estimates_to_email"],
}


class SepaSequenceTypes(models.TextChoices):
    RECURRING = "RCUR", _("Recurring")
    FIRST = "FRST", _("First")
    FINAL = "FNAL", _("Final")
    ONE_OFF = "OOFF", _("One-off")


class Contact(MoneybirdResourceModel):
    company_name = models.CharField(
        verbose_name=_("company name"),
        max_length=255,
        null=True,
        blank=True,
    )
    first_name = models.CharField(
        verbose_name=_("first name"),
        max_length=255,
        null=True,
        blank=True,
    )
    last_name = models.CharField(
        verbose_name=_("last name"),
        max_length=255,
        null=True,
        blank=True,
    )
    address_1 = models.CharField(
        verbose_name=_("address 1"),
        max_length=255,
        null=True,
        blank=True,
    )
    address_2 = models.CharField(
        verbose_name=_("address 2"),
        max_length=255,
        null=True,
        blank=True,
    )
    zip_code = models.CharField(
        verbose_name=_("zip code"),
        max_length=50,
        null=True,
        blank=True,
    )
    city = models.CharField(
        verbose_name=_("city"),
        max_length=255,
        null=True,
        blank=True,
    )
    country = CountryField(verbose_name=_("country"), default="NL")
    phone = models.CharField(
        verbose_name=_("phone"),
        max_length=255,
        null=True,
        blank=True,
    )
    customer_id = models.CharField(
        verbose_name=_("customer id"),
        max_length=255,
        null=True,
        blank=True,
    )
    tax_number = models.CharField(
        verbose_name=_("tax number"),
        max_length=50,
        null=True,
        blank=True,
    )
    chamber_of_commerce = models.CharField(
        verbose_name=_("chamber of commerce"),
        max_length=50,
        null=True,
        blank=True,
    )
    bank_account = IBANField(
        verbose_name=_("bank account"),
        include_countries=IBAN_SEPA_COUNTRIES,
        blank=True,
        null=True,
    )
    attention = models.CharField(
        verbose_name=_("attention"),
        max_length=255,
        null=True,
        blank=True,
    )
    email = models.EmailField(
        verbose_name=_("email"),
        null=True,
        blank=True,
    )
    email_ubl = models.BooleanField(verbose_name=_("email ubl"), default=False)
    send_invoices_to_attention = models.CharField(
        verbose_name=_("send invoices to (attention)"),
        max_length=255,
        null=True,
        blank=True,
    )
    send_invoices_to_email = models.EmailField(
        verbose_name=_("send invoices to (email)"),
        null=True,
        blank=True,
    )
    send_estimates_to_attention = models.CharField(
        verbose_name=_("send estimates to (attention)"),
        max_length=255,
        null=True,
        blank=True,
    )
    send_estimates_to_email = models.EmailField(
        verbose_name=_("send estimates to (email)"),
        null=True,
        blank=True,
    )
    sepa_active = models.BooleanField(verbose_name=_("SEPA active"), default=False)
    sepa_iban = IBANField(
        verbose_name=_("SEPA IBAN"),
        include_countries=IBAN_SEPA_COUNTRIES,
        blank=True,
        null=True,
    )
    sepa_iban_account_name = models.CharField(
        verbose_name=_("SEPA IBAN account name"),
        max_length=255,
        null=True,
        blank=True,
    )
    sepa_bic = BICField(verbose_name=_("SEPA BIC"), blank=True, null=True)
    sepa_mandate_id = models.CharField(
        verbose_name=_("SEPA mandate id"),
        max_length=50,
        null=True,
        blank=True,
    )
    sepa_mandate_date = models.DateField(
        verbose_name=_("SEPA mandate date"), null=True, blank=True
    )
    sepa_sequence_type = models.CharField(
        verbose_name=_("SEPA sequence type"),
        max_length=4,
        null=True,
        blank=True,
        choices=SepaSequenceTypes.choices,
    )
    moneybird_payments_mandate = models.BooleanField(
        verbose_name=_("Moneybird Payments mandate"), default=False
    )
    tax_number_valid = models.BooleanField(
        verbose_name=_("tax number valid"), default=False
    )
    sales_invoices_url = models.URLField(
        verbose_name=_("sales invoices url"), blank=True, max_length=2048, null=True
    )

    # TODO calculate paid bails

    def clean(self):
        super().clean()
        errors = {}

        if not any([self.company_name, self.first_name, self.last_name]):
            errors.update(
                {
                    "company_name": _(
                        "Contact must either have a company name, or first and last name."
                    )
                }
            )
            errors.update(
                {
                    "first_name": _(
                        "Contact must either have a company name, or first and last name."
                    )
                }
            )
            errors.update(
                {
                    "last_name": _(
                        "Contact must either have a company name, or first and last name."
                    )
                }
            )

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        if self.company_name:
            return self.company_name
        return f"{self.first_name} {self.last_name}"

    class Meta:
        verbose_name = _("contact")
        verbose_name_plural = _("contacts")
        ordering = ["company_name", "last_name", "first_name"]

    @property
    def has_mandate(self):
        """Whether invoices can be collected, by Moneybird Payments or our own bank."""
        return self.moneybird_payments_mandate or self.sepa_active

    @property
    def is_used(self):
        return any(
            relation.related_model._base_manager.filter(
                **{relation.field.name: self}
            ).exists()
            for relation in self._meta.related_objects
        )

    def get_moneybird_path(self):
        return f"contacts/{self.moneybird_id}"

    def push_to_moneybird(self, fields=tuple(MONEYBIRD_FIELDS)):
        """
        Send details to Moneybird, and take over what they are there now.

        Only the given fields are sent, so nothing else can be overwritten. A contact
        that is not on Moneybird yet is created there.
        """
        administration = get_moneybird_administration()
        if self.moneybird_id is None:
            fields = MONEYBIRD_FIELDS
        details = {
            name: str(getattr(self, field) or "")
            for field in fields
            for name in MONEYBIRD_FIELDS[field]
        }
        if self.moneybird_id is None:
            data = administration.post("contacts", {"contact": details})
        else:
            data = administration.patch(
                f"contacts/{self.moneybird_id}", {"contact": details}
            )
        self.moneybird_id = int(data["id"])
        for name, value in ContactResourceType.get_model_kwargs(data).items():
            setattr(self, name, value)
        try:
            with transaction.atomic():
                self.save()
        except IntegrityError:
            # The webhook about the new contact was faster
            with transaction.atomic():
                copies = Contact.objects.filter(moneybird_id=self.moneybird_id)
                copies.exclude(pk=self.pk).delete()
                self.save()

    def get_payments_mandate_url(self):
        administration = get_moneybird_administration()
        response = administration.post(
            f"contacts/{self.moneybird_id}/moneybird_payments_mandate/url", data={}
        )
        return response.get("url")


class ContactResourceType(MoneybirdResourceType):
    entity_type = "Contact"
    api_path = "contacts"
    model = Contact

    @classmethod
    def get_model_kwargs(cls, data):
        mandate_date = data["sepa_mandate_date"]
        return {
            "company_name": data["company_name"],
            "first_name": data["firstname"],
            "last_name": data["lastname"],
            "address_1": data["address1"],
            "address_2": data["address2"],
            "zip_code": data["zipcode"],
            "city": data["city"],
            "country": data["country"],
            "phone": data["phone"],
            "customer_id": data["customer_id"],
            "tax_number": data["tax_number"],
            "chamber_of_commerce": data["chamber_of_commerce"],
            "bank_account": data["bank_account"],
            "attention": data["attention"],
            "email": data["email"],
            "email_ubl": data["email_ubl"],
            "send_invoices_to_attention": data["send_invoices_to_attention"],
            "send_invoices_to_email": data["send_invoices_to_email"],
            "send_estimates_to_attention": data["send_estimates_to_attention"],
            "send_estimates_to_email": data["send_estimates_to_email"],
            "sepa_active": data["sepa_active"] or False,
            "sepa_iban": data["sepa_iban"],
            "sepa_iban_account_name": data["sepa_iban_account_name"],
            "sepa_bic": data["sepa_bic"],
            "sepa_mandate_id": data["sepa_mandate_id"],
            "sepa_mandate_date": (
                datetime.fromisoformat(mandate_date).date() if mandate_date else None
            ),
            "sepa_sequence_type": data["sepa_sequence_type"],
            "moneybird_payments_mandate": data.get("moneybird_payments_mandate")
            or False,
            "tax_number_valid": data["tax_number_valid"] or False,
            "sales_invoices_url": data["sales_invoices_url"],
        }

    @classmethod
    def delete_from_moneybird(cls, moneybird_id):
        """Keep contacts that still belong to something, such as a ticket."""
        contact = Contact.objects.filter(moneybird_id=moneybird_id).first()
        if contact is None:
            return
        if contact.is_used:
            logging.info(f"Contact {contact.pk} is gone on Moneybird, but still used")
            return
        contact.delete()
