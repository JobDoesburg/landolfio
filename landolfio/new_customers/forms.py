import logging
import re

from django.conf import settings
from django.forms import Textarea, models
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _
from django_countries import countries

from accounting.models import Contact
from new_customers.models import NewCustomer
from new_customers.services import detect_duplicate_contact, get_changed_details

AUTOCOMPLETE = {
    "first_name": "given-name",
    "last_name": "family-name",
    "email": "email",
    "phone": "tel",
    "address_1": "address-line1",
    "address_2": "address-line2",
    "zip_code": "postal-code",
    "city": "address-level2",
    "company_name": "organization",
    "country": "country",
}


class NewContactForm(models.ModelForm):
    class Meta:
        model = Contact
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "address_1",
            "zip_code",
            "city",
            "company_name",
            "address_2",
            "country",
        ]

    changed_details = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.required = name not in ("company_name", "address_2")
            field.widget.attrs["autocomplete"] = AUTOCOMPLETE[name]
        self.fields["company_name"].help_text = _("Optional")
        self.fields["address_2"].help_text = _("Optional")
        self.fields["address_1"].label = _("Street and house number")
        self.fields["address_2"].label = _("Extra address line")
        self.fields["zip_code"].widget.attrs["autocapitalize"] = "characters"
        self.fields["phone"].widget.input_type = "tel"
        if get_language() != settings.LANGUAGE_CODE:
            # They may well live elsewhere, so do not assume the Netherlands
            self.initial["country"] = ""
            self.fields["country"].choices = [
                ("", _("Choose a country")),
                *countries,
            ]

    @property
    def has_optional_details(self):
        """Whether one of the fields that are hidden at first needs attention."""
        names = ("company_name", "address_2")
        return any(
            self[name].errors
            or (self[name].value() or "") != (self[name].initial or "")
            for name in names
        )

    def clean(self):
        data = super().clean()
        for name, value in list(data.items()):
            if re.search(r"://|www\.", str(value or ""), re.IGNORECASE):
                self.add_error(name, _("This cannot contain a link."))
        return data

    def save(self, commit=True):
        contact = super().save(commit=False)

        # Check if this contact already exists
        existing_contact = detect_duplicate_contact(contact)
        if existing_contact is not None:
            logging.info(
                f"Found existing contact while saving form, not creating a new one: {existing_contact.pk}"
            )
            self.changed_details = get_changed_details(
                existing_contact, self.cleaned_data
            )
            return existing_contact

        if commit:
            contact.save()
        return contact


class NewCustomerForm(models.ModelForm):
    class Meta:
        model = NewCustomer
        fields = [
            "wants_sepa_mandate",
            "description",
        ]
        widgets = {
            "description": Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["wants_sepa_mandate"].initial = True
        self.fields["wants_sepa_mandate"].label = _("Pay by SEPA direct debit")
        self.fields["wants_sepa_mandate"].help_text = _(
            "All invoices are then collected from your bank account automatically. "
            "After submitting you approve this through your own bank, by paying €0.15 "
            "once."
        )
        self.fields["description"].label = _("Remarks")
        self.fields["description"].help_text = _("Optional")
