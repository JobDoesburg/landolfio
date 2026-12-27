from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact
from inventory.models.sale import Sale
from inventory_frontend.forms.fields import (
    HTML5DateInput,
    PriceField,
    SentOnceMixin,
)


class SaleForm(SentOnceMixin, forms.ModelForm):
    contact_id = forms.IntegerField(required=False, widget=forms.HiddenInput())
    sold_on = forms.DateField(
        widget=HTML5DateInput(attrs={"class": "form-control"}),
        input_formats=["%Y-%m-%d"],
        localize=False,
        label=_("Date"),
        initial=date.today,
    )
    is_paid = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        label=_("The customer has paid already"),
    )

    class Meta:
        model = Sale
        fields = [
            "customer",
            "email",
            "sold_on",
            "payment_method",
            "send_invoice",
            "notes",
        ]
        widgets = {
            "customer": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                    "data-autocomplete": "contact",
                }
            ),
            "email": forms.EmailInput(
                attrs={"class": "form-control", "autocomplete": "off"}
            ),
            "payment_method": forms.RadioSelect,
            "send_invoice": forms.RadioSelect(
                choices=[(False, _("Draft invoice")), (True, _("Send right away"))]
            ),
            "notes": forms.Textarea(attrs={"class": "form-control", "rows": 2}),
        }
        labels = {"customer": _("Name of the customer")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("contact_id", self.instance.contact_id)
        self.initial["is_paid"] = self.instance.paid_on is not None

    def clean(self):
        data = super().clean()
        self.instance.contact = Contact.objects.filter(
            pk=data.get("contact_id")
        ).first()
        if data.get("send_invoice") and not data.get("email"):
            self.add_error("email", _("Fill in to which address the invoice goes."))
        return data

    def save(self, commit=True):
        if not self.cleaned_data["is_paid"]:
            self.instance.paid_on = None
        elif self.instance.paid_on is None:
            self.instance.paid_on = self.cleaned_data["sold_on"]
        return super().save(commit)


class SaleLineForm(forms.Form):
    """Something without a number, such as a case or rosin."""

    use_required_attribute = False

    extra_description = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
        label=_("What is it?"),
    )
    extra_price = PriceField(required=True, label=_("Price"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, auto_id=False, **kwargs)

    @classmethod
    def from_rows(cls, data):
        names = list(cls.base_fields)
        rows = [
            dict(zip(names, row))
            for row in zip(*(data.getlist(name) for name in names))
        ]
        return [cls(row) for row in rows if any(v.strip() for v in row.values())]
