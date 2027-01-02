from datetime import date

from django import forms
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact
from inventory.models.asset import (
    ISSUED_STATES,
    STATES_WITH_LOCATION,
    Asset,
    AssetStates,
)
from inventory.models.collection import Collection
from inventory.models.location import get_location_tree
from inventory.models.status_type import get_status_choices
from inventory.numbers import (
    format_asset_name,
    get_asset_numbers,
    get_next_registration_number,
    normalize_asset_name,
)
from inventory.services import change_status, review_photos
from inventory_frontend.forms.fields import HTML5DateInput, LocationChoiceField
from inventory_frontend.names import join_names


class UniqueNumberMixin:
    """Write numbers in one way, so that V12, v12 and V 12 are the same asset."""

    def clean_name(self):
        name = self.cleaned_data["name"]
        if name == self.instance.name:
            return name
        name = format_asset_name(name)
        used = get_asset_numbers().get(normalize_asset_name(name), [])
        if any(pk != self.instance.pk for pk in used):
            raise forms.ValidationError(
                _("There already is an instrument with the number %(name)s."),
                params={"name": name},
            )
        return name


class AssetForm(UniqueNumberMixin, forms.ModelForm):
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

    field_order = ["category", "size", "collection", "name", "initial_status"]

    class Meta:
        model = Asset
        fields = [
            "name",
            "category",
            "size",
            "collection",
            "description",
            "owner_name",
            "location",
            "location_nr",
            "listing_price",
            "purchase_value_asset",
            "start_date",
            "is_margin_asset",
        ]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                    "data-number": "",
                }
            ),
            "category": forms.Select(attrs={"class": "form-select"}),
            "size": forms.Select(attrs={"class": "form-select"}),
            "collection": forms.Select(attrs={"class": "form-select"}),
            "description": forms.TextInput(attrs={"class": "form-control"}),
            "owner_name": forms.TextInput(attrs={"class": "form-control"}),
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
            self.fields["initial_status"].choices = [
                ("", _("Choose a status")),
                *get_status_choices(),
            ]
            self.initial["start_date"] = date.today()
        else:
            del self.fields["initial_status"]
            if self.instance.current_status not in STATES_WITH_LOCATION:
                del self.fields["location"]
                del self.fields["location_nr"]

        if self.instance._state.adding or self.instance.collection.is_ours:
            del self.fields["owner_name"]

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

    def add_initial_status(self):
        """Start the history of a new asset, on the day that it was bought."""
        today = date.today()
        self.instance.create_status_change(
            new_status=self.cleaned_data["initial_status"],
            status_date=min(self.instance.start_date or today, today),
            comments=gettext("Initial status"),
        )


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
        self.taken_back = []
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
                    % {"names": join_names(names)},
                )

    def apply(self, asset):
        """
        Change the status of the asset, as filled in in this form.

        Returns whether the new status is now the current status of the asset.
        """
        data = self.cleaned_data
        was_issued = asset.current_status in ISSUED_STATES
        change_status(
            asset,
            data["new_status"],
            data["status_date"],
            comments=data["comments"],
            contact=data["contact"],
            location=data["location"],
            location_nr=data["location_nr"],
        )
        if was_issued and asset.current_status not in ISSUED_STATES:
            self.taken_back.append(asset)
        if data["photos"]:
            review_photos(asset, data["photos"], data["status_date"])
        return not data["new_status"] or asset.current_status == data["new_status"]


class RegistrationForm(UniqueNumberMixin, forms.ModelForm):
    """An instrument of somebody else, of which only a few things have to be known."""

    is_here = forms.TypedChoiceField(
        choices=[(1, _("Yes, it stays here")), (0, _("No, we only take photos"))],
        coerce=lambda value: bool(int(value)),
        initial=1,
        widget=forms.RadioSelect,
        label=_("Does it stay with us?"),
    )

    class Meta:
        model = Asset
        fields = [
            "category",
            "size",
            "description",
            "owner_name",
            "collection",
            "listing_price",
            "name",
        ]
        widgets = {
            "category": forms.Select(
                attrs={"class": "form-select", "data-category": ""}
            ),
            "size": forms.Select(attrs={"class": "form-select", "data-size": ""}),
            "description": forms.TextInput(attrs={"class": "form-control"}),
            "owner_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "off"}
            ),
            "collection": forms.RadioSelect,
            "listing_price": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01", "min": "0"}
            ),
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                    "autocapitalize": "characters",
                }
            ),
        }
        labels = {
            "category": _("What is it?"),
            "description": _("Brand or description"),
            "owner_name": _("Whose is it?"),
            "name": _("Instrument number"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].required = False
        self.fields["category"].empty_label = _("Choose")
        self.fields["size"].empty_label = "–"
        collections = self.fields["collection"]
        collections.queryset = Collection.objects.filter(is_ours=False)
        collections.empty_label = None
        collections.initial = collections.queryset.first()

    def clean_name(self):
        """A number of its own is not needed, then it gets the next one."""
        return super().clean_name() or get_next_registration_number()

    @property
    def status(self):
        if self.cleaned_data["is_here"]:
            return AssetStates.AVAILABLE
        return AssetStates.UNKNOWN

    def save(self, commit=True):
        self.instance.local_status = self.status
        return super().save(commit)


class UploadForm(forms.Form):
    """A photo or another file, with an id that stays the same if it is sent again."""

    file = forms.FileField()
    upload_id = forms.UUIDField()
