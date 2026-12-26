from django import forms
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact
from inventory.models.asset import Asset
from inventory_frontend.forms.fields import HTML5DateInput
from new_customers.models import NewCustomer
from new_rental_customers.models import NewRentalCustomer
from tickets.models import Ticket, TicketType


class TicketForm(forms.ModelForm):
    contact_name = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": _("Search for contact..."),
                "autocomplete": "off",
                "data-autocomplete": "contact",
                "data-invalid": _("Choose a contact from the suggestions."),
            }
        ),
        label=_("Contact"),
    )
    contact_id = forms.IntegerField(required=False, widget=forms.HiddenInput())
    assets = forms.ModelMultipleChoiceField(
        queryset=Asset.objects.all(), required=False, label=_("Instruments")
    )
    date_due = forms.DateField(
        required=False,
        widget=HTML5DateInput(attrs={"class": "form-control"}),
        input_formats=["%Y-%m-%d"],
        localize=False,
        label=_("Postpone until"),
    )

    contact_required = False

    class Meta:
        model = Ticket
        fields = ["ticket_type", "assets", "description", "date_due", "assigned_to"]
        widgets = {
            "ticket_type": forms.Select(attrs={"class": "form-select"}),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "assigned_to": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.is_new = self.instance._state.adding
        contact = self.instance.contact
        if contact:
            self.initial["contact_name"] = str(contact)
            self.initial["contact_id"] = contact.pk
        users = self.fields["assigned_to"].queryset
        self.fields["assigned_to"].queryset = users.filter(
            Q(is_active=True) | Q(pk=self.instance.assigned_to_id)
        )
        self.fields["assigned_to"].empty_label = _("Nobody")
        if "ticket_type" in self.fields:
            types = TicketType.objects.filter(code_defined=False)
            self.fields["ticket_type"].required = False
            self.fields["ticket_type"].queryset = types | TicketType.objects.filter(
                pk=self.instance.ticket_type_id
            )
            self.fields["ticket_type"].empty_label = "–"

    @property
    def chosen_assets(self):
        """The instruments that are already chosen in this form."""
        field = self["assets"]
        values = [getattr(value, "pk", value) for value in field.value() or []]
        try:
            return self.fields["assets"].clean(values)
        except forms.ValidationError:
            return []

    def clean(self):
        data = super().clean()
        contact = None
        if data.get("contact_id"):
            contact = Contact.objects.filter(pk=data["contact_id"]).first()
        if contact is None and (
            self.contact_required or (data.get("contact_name") or "").strip()
        ):
            self.add_error("contact_name", _("Choose a contact from the suggestions."))
        self.instance.contact = contact
        return data

    def _save_m2m(self):
        """Keep the instruments found in the text if none are chosen for a new ticket."""
        if self.is_new and not self.cleaned_data["assets"]:
            return
        super()._save_m2m()


class NewCustomerTicketForm(TicketForm):
    contact_required = True

    class Meta(TicketForm.Meta):
        model = NewCustomer
        fields = [
            "assets",
            "wants_sepa_mandate",
            "description",
            "date_due",
            "assigned_to",
        ]
        widgets = TicketForm.Meta.widgets | {
            "wants_sepa_mandate": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            )
        }
        labels = {
            "wants_sepa_mandate": _("Wants to pay by direct debit"),
            "description": _("Remarks"),
        }


class NewRentalCustomerTicketForm(NewCustomerTicketForm):
    date_received = forms.DateField(
        required=False,
        widget=HTML5DateInput(attrs={"class": "form-control"}),
        input_formats=["%Y-%m-%d"],
        localize=False,
        label=_("Received on"),
    )

    class Meta(NewCustomerTicketForm.Meta):
        model = NewRentalCustomer
        fields = [
            "assets",
            "instrument_numbers",
            "date_received",
            "rental_price",
            "affiliate_name",
            "wants_reduced_liability",
            "wants_sepa_mandate",
            "description",
            "date_due",
            "assigned_to",
        ]
        widgets = NewCustomerTicketForm.Meta.widgets | {
            "instrument_numbers": forms.Textarea(
                attrs={"class": "form-control", "rows": 2}
            ),
            "rental_price": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01", "min": "0"}
            ),
            "affiliate_name": forms.TextInput(attrs={"class": "form-control"}),
            "wants_reduced_liability": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
        }
        labels = NewCustomerTicketForm.Meta.labels | {
            "instrument_numbers": _("Numbers given by the customer"),
            "rental_price": _("Rental price"),
            "affiliate_name": _("Received from"),
            "wants_reduced_liability": _("Wants reduced liability"),
        }
