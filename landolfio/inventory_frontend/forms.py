from datetime import date

from django import forms
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact
from inventory.models.asset import STATES_WITH_LOCATION, Asset, AssetStates
from inventory.models.location import Location, get_location_tree
from inventory.models.status_type import get_status_labels
from inventory.services import (
    change_status,
    find_assets_by_number,
    review_photos,
)
from inventory_frontend.status_actions import ARCHIVED_STATES
from new_customers.models import NewCustomer
from new_rental_customers.models import NewRentalCustomer
from tickets.models import Ticket, TicketType


class LocationChoiceField(forms.ModelChoiceField):
    """Choose a location from the location tree."""

    def __init__(self, **kwargs):
        kwargs.setdefault("queryset", Location.objects.all())
        kwargs.setdefault("widget", forms.Select(attrs={"class": "form-select"}))
        kwargs.setdefault("label", _("Location"))
        super().__init__(**kwargs)

    def set_locations(self, locations):
        self.choices = [("", self.empty_label)] + [
            (location.pk, str(location)) for location in locations
        ]


class HTML5DateInput(forms.DateInput):
    input_type = "date"

    def format_value(self, value):
        if value is None:
            return ""
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d")
        return str(value)


class AssetForm(forms.ModelForm):
    start_date = forms.DateField(
        required=False,
        widget=HTML5DateInput(attrs={"class": "form-control"}),
        input_formats=["%Y-%m-%d"],
        localize=False,
        label=_("Start Date"),
    )
    location = LocationChoiceField(required=False)
    initial_status = forms.ChoiceField(
        choices=[("", _("Choose a status"))] + list(AssetStates.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
        label=_("Status"),
    )

    field_order = ["name", "category", "size", "collection", "initial_status"]

    class Meta:
        model = Asset
        fields = [
            "name",
            "category",
            "size",
            "collection",
            "location",
            "location_nr",
            "listing_price",
            "purchase_value_asset",
            "start_date",
            "is_margin_asset",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "size": forms.Select(attrs={"class": "form-select"}),
            "collection": forms.Select(attrs={"class": "form-select"}),
            "location_nr": forms.NumberInput(attrs={"class": "form-control"}),
            "listing_price": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01"}
            ),
            "purchase_value_asset": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01"}
            ),
            "is_margin_asset": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Make certain fields optional
        self.fields["size"].required = False
        self.fields["location"].required = False
        self.fields["location_nr"].required = False
        self.fields["listing_price"].required = False
        self.fields["purchase_value_asset"].required = False
        self.fields["start_date"].required = False
        self.fields["is_margin_asset"].required = False

        for name in ("category", "size", "collection", "location"):
            self.fields[name].empty_label = "–"
        self.fields["location"].set_locations(get_location_tree())

        if self.instance._state.adding:
            labels = get_status_labels()
            self.fields["initial_status"].choices = [("", _("Choose a status"))] + [
                (status, labels[status].capitalize()) for status in AssetStates.values
            ]
            self.initial["start_date"] = date.today()
        else:
            del self.fields["initial_status"]
            if self.instance.current_status not in STATES_WITH_LOCATION:
                del self.fields["location"]
                del self.fields["location_nr"]

        # If asset is linked to Moneybird, make financial fields readonly
        if self.instance.moneybird_asset_id:
            readonly_fields = ["is_margin_asset", "start_date", "purchase_value_asset"]
            for field_name in readonly_fields:
                if field_name in self.fields:
                    self.fields[field_name].disabled = True
                    self.fields[field_name].widget.attrs["readonly"] = True
                    self.fields[field_name].help_text = _(
                        "This field is read-only because the asset is linked to Moneybird."
                    )

    def clean(self):
        data = super().clean()
        status = data.get("initial_status")
        if status and data.get("location") and status not in STATES_WITH_LOCATION:
            self.add_error(
                "location", _("An asset with this status cannot have a location.")
            )
        if data.get("location_nr") and not data.get("location"):
            if self.initial.get("location"):
                data["location_nr"] = None
            else:
                self.add_error("location", _("Choose a location for this number."))
        return data

    def save(self, commit=True):
        if "initial_status" in self.cleaned_data:
            self.instance.local_status = self.cleaned_data["initial_status"]
        return super().save(commit)


class StatusChangeForm(forms.Form):
    """Form for changing the status of one or more assets."""

    new_status = forms.ChoiceField(
        choices=[("", _("No change"))] + list(AssetStates.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
        label=_("New Status"),
        required=False,
    )
    status_date = forms.DateField(
        widget=HTML5DateInput(attrs={"class": "form-control"}),
        input_formats=["%Y-%m-%d"],
        localize=False,
        label=_("Date"),
        initial=date.today,
    )
    contact_name = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": _("Search for contact..."),
                "autocomplete": "off",
                "data-autocomplete": "contact",
            }
        ),
        label=_("Contact"),
    )
    contact_id = forms.IntegerField(required=False, widget=forms.HiddenInput())
    location = LocationChoiceField(required=False)
    location_nr = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=32767,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
        label=_("Location number"),
    )
    comments = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
        label=_("Comments"),
    )
    photos = forms.ChoiceField(
        required=False,
        choices=[
            ("good", _("Still good")),
            ("new", _("New ones needed")),
            ("", _("Check later")),
        ],
        label=_("Photos"),
    )
    sync_to_moneybird = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        label=_("Also process this on Moneybird"),
    )

    def __init__(self, *args, assets=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.assets = assets
        self.fields["location"].set_locations(get_location_tree())

    def clean(self):
        data = super().clean()
        data["contact"] = None
        if data.get("contact_id"):
            data["contact"] = Contact.objects.filter(pk=data["contact_id"]).first()
        if data.get("contact_name", "").strip() and data["contact"] is None:
            self.add_error("contact_name", _("Choose a contact from the suggestions."))
        if data.get("location"):
            self.clean_new_location(data.get("new_status"))
        elif data.get("location_nr") and any(a.location is None for a in self.assets):
            self.add_error("location", _("Choose a location for this number."))
        return data

    def clean_new_location(self, new_status):
        if new_status and new_status not in STATES_WITH_LOCATION:
            self.add_error(
                "location", _("An asset with this status cannot have a location.")
            )
        elif not new_status:
            names = [
                asset.name
                for asset in self.assets
                if asset.current_status not in STATES_WITH_LOCATION
            ]
            if names:
                self.add_error(
                    "location",
                    _("The current status does not allow a location: %(names)s")
                    % {"names": ", ".join(names)},
                )

    def apply(self, asset):
        """
        Change the status of the asset, as filled in in this form.

        Returns whether the new status is now the current status of the asset.
        """
        data = self.cleaned_data
        change_status(
            asset,
            data["new_status"],
            data["status_date"],
            comments=data["comments"],
            contact=data["contact"],
            location=data["location"],
            location_nr=data["location_nr"],
        )
        if data["photos"]:
            review_photos(asset, data["photos"], data["status_date"])
        return not data["new_status"] or asset.current_status == data["new_status"]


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


class HandOutForm(forms.Form):
    """Form to record which assets a customer took along."""

    numbers = forms.CharField(required=False, max_length=200, label=_("Number"))
    assets = forms.ModelMultipleChoiceField(
        queryset=Asset.objects.select_related("category", "size"), required=False
    )
    comments = forms.CharField(
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
        label=_("Name or phone number of the customer"),
    )
    note = forms.CharField(
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
        label=_("Note"),
    )
    status_date = forms.DateField(
        widget=HTML5DateInput(attrs={"class": "form-control"}),
        input_formats=["%Y-%m-%d"],
        localize=False,
        label=_("Date"),
        initial=date.today,
    )

    def clean(self):
        data = super().clean()
        typed, unknown = find_assets_by_number(data.get("numbers", ""))
        if unknown or (data.get("numbers") and not typed):
            self.add_error(
                "numbers",
                _("We do not know this number: %(names)s")
                % {"names": ", ".join(unknown) or data["numbers"]},
            )
        order = self.data.getlist("assets")
        picked = sorted(
            data.get("assets") or [], key=lambda asset: order.index(str(asset.pk))
        )
        assets = list(dict.fromkeys([*picked, *typed]))
        archived = [a.name for a in assets if a.current_status in ARCHIVED_STATES]
        if archived:
            self.add_error(
                "numbers",
                _("This was already sold or amortized: %(names)s")
                % {"names": ", ".join(archived)},
            )
        if not assets and not self.errors:
            self.add_error("numbers", _("Type the number of the instrument."))
        data["handed_out"] = assets
        data["all_comments"] = "\n".join(
            filter(None, (data.get(name, "").strip() for name in ("comments", "note")))
        )
        return data
