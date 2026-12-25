from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact
from inventory.models.asset import STATES_WITH_LOCATION, Asset, AssetStates
from inventory.models.location import Location, get_location_tree
from inventory.models.status_type import get_status_labels
from inventory.services import change_status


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
        return not data["new_status"] or asset.current_status == data["new_status"]
