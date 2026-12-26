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
