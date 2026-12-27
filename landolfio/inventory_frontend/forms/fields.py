import uuid
from decimal import Decimal

from django import forms
from django.utils.translation import gettext_lazy as _

from inventory.models.location import Location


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


class PriceField(forms.DecimalField):
    def __init__(self, **kwargs):
        super().__init__(
            **{
                "required": False,
                "min_value": 0,
                "max_digits": 10,
                "decimal_places": 2,
                "widget": forms.NumberInput(
                    attrs={
                        "class": "form-control",
                        "inputmode": "decimal",
                        "data-price": "",
                    }
                ),
            }
            | kwargs
        )


class CostsField(PriceField):
    """An amount that is 0 if it is left empty."""

    def prepare_value(self, value):
        return value or None

    def clean(self, value):
        return super().clean(value) or Decimal(0)


class SentOnceMixin:
    """A form to add something, with an id that stays the same if it is sent again."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance._state.adding:
            self.fields["form_id"] = forms.UUIDField(
                required=False, initial=uuid.uuid4, widget=forms.HiddenInput()
            )

    def find_saved(self):
        """What was saved when this form was sent before, if it was."""
        self.full_clean()
        form_id = self.cleaned_data.get("form_id")
        if form_id is None:
            return None
        return self._meta.model.objects.current().filter(form_id=form_id).first()

    def save(self, commit=True):
        if "form_id" in self.fields:
            self.instance.form_id = self.cleaned_data["form_id"]
        return super().save(commit)
