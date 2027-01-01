from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _

from accounting.models import Contact
from inventory.models.asset import Asset
from inventory.numbers import find_assets_by_number
from inventory_frontend.forms.fields import HTML5DateInput
from inventory_frontend.status_actions import ARCHIVED_STATES


class HandOutForm(forms.Form):
    """Form to record which assets a customer took along."""

    numbers = forms.CharField(
        required=False, max_length=200, label=_("Instrument number")
    )
    assets = forms.ModelMultipleChoiceField(
        queryset=Asset.objects.select_related("category", "size"), required=False
    )
    comments = forms.CharField(
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "autocomplete": "off",
                "data-autocomplete": "contact",
            }
        ),
        label=_("Name or phone number of the customer"),
    )
    contact_id = forms.IntegerField(required=False, widget=forms.HiddenInput())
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
        customer, note = (data.get(name, "").strip() for name in ("comments", "note"))
        data["has_customer"] = bool(customer)
        data["contact"] = (
            Contact.objects.filter(pk=data.get("contact_id")).first()
            if customer
            else None
        )
        data["all_comments"] = "\n".join(
            filter(None, ("" if data["contact"] else customer, note))
        )
        return data
