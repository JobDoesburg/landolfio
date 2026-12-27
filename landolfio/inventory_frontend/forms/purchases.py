from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.purchase import Purchase, divide
from inventory.numbers import format_asset_name
from inventory_frontend.forms.fields import (
    HTML5DateInput,
    PriceField,
    SentOnceMixin,
)


class OptionalDateField(forms.DateField):
    def __init__(self, **kwargs):
        super().__init__(
            **{
                "required": False,
                "widget": HTML5DateInput(attrs={"class": "form-control"}),
                "input_formats": ["%Y-%m-%d"],
                "localize": False,
            }
            | kwargs
        )


class PurchaseForm(SentOnceMixin, forms.ModelForm):
    """
    What was ordered where, and how it was paid.

    If something is delivered that nobody entered as an order, less has to be known.
    """

    contact_id = forms.IntegerField(required=False, widget=forms.HiddenInput())
    ordered_on = OptionalDateField(
        required=True, label=_("Date of the order"), initial=date.today
    )
    paid_on = OptionalDateField(label=_("Paid on"))
    extra_costs = PriceField(label=_("Shipping and other costs"))
    paid_amount = PriceField(label=_("Paid from the bank account, in euros"))

    class Meta:
        model = Purchase
        fields = [
            "supplier",
            "kind",
            "collection",
            "ordered_on",
            "url",
            "notes",
            "currency",
            "extra_costs",
            "paid_on",
            "paid_amount",
        ]
        widgets = {
            "supplier": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                    "data-autocomplete": "contact",
                }
            ),
            "kind": forms.RadioSelect,
            "collection": forms.Select(attrs={"class": "form-select"}),
            "url": forms.URLInput(
                attrs={"class": "form-control", "placeholder": "https://"}
            ),
            "notes": forms.Textarea(attrs={"class": "form-control", "rows": 2}),
            "currency": forms.Select(
                attrs={"class": "form-select", "data-currency": ""}
            ),
        }
        labels = {
            "supplier": _("Who did you buy it from?"),
            "url": _("Link to the order or the advertisement"),
        }

    def __init__(self, *args, is_unordered=False, **kwargs):
        super().__init__(*args, **kwargs)
        is_new = self.instance._state.adding
        self.fields["supplier"].required = not is_unordered and (
            is_new or bool(self.instance.supplier)
        )
        self.fields["collection"].empty_label = None
        self.fields["collection"].queryset = Collection.objects.filter(is_ours=True)
        del self.fields["paid_amount"].widget.attrs["data-price"]
        if is_unordered:
            self.fields["ordered_on"].label = _("Date of the delivery")
        if is_new:
            self.fields["collection"].initial = (
                self.fields["collection"].queryset.order_by("-commerce", "pk").first()
            )
            if not is_unordered:
                self.fields["paid_on"].initial = date.today
        else:
            self.initial["contact_id"] = self.instance.contact_id
            for name in ("extra_costs", "paid_on", "paid_amount"):
                del self.fields[name]

    def clean_extra_costs(self):
        return self.cleaned_data["extra_costs"] or 0

    def save(self, commit=True):
        self.instance.contact = Contact.objects.filter(
            pk=self.cleaned_data["contact_id"]
        ).first()
        if "currency" in self.changed_data:
            self.instance.prices_include_vat = not self.instance.is_foreign
        return super().save(commit)


class KindForm(forms.Form):
    """What an instrument is: the kind, the size and a description."""

    use_required_attribute = False

    category = forms.ModelChoiceField(
        queryset=Category.objects.all(),
        required=False,
        empty_label=_("Not known yet"),
        widget=forms.Select(attrs={"class": "form-select", "data-category": ""}),
        label=_("What is it?"),
    )
    size = forms.ModelChoiceField(
        queryset=Size.objects.all(),
        required=False,
        empty_label="–",
        widget=forms.Select(attrs={"class": "form-select", "data-size": ""}),
        label=_("Size"),
    )
    description = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
        label=_("Brand or description"),
    )

    def __init__(self, *args, choices, **kwargs):
        super().__init__(*args, auto_id=False, **kwargs)
        for name in ("category", "size"):
            self.fields[name].choices = [
                ("", self.fields[name].empty_label),
                *choices[name],
            ]

    @staticmethod
    def get_choices():
        return {
            "category": [
                (category.pk, category.name_singular.capitalize())
                for category in Category.objects.all()
            ],
            "size": [(size.pk, size.name) for size in Size.objects.all()],
        }


class PurchaseLineForm(KindForm):
    """Several instruments of the same kind, on one line of an order."""

    EACH, TOGETHER = "each", "together"

    quantity = forms.IntegerField(
        min_value=1,
        max_value=100,
        initial=1,
        widget=forms.NumberInput(attrs={"class": "form-control", "data-quantity": ""}),
        label=_("Quantity"),
    )
    price = PriceField(label=_("Price"))
    price_for = forms.ChoiceField(
        required=False,
        choices=[(EACH, _("each")), (TOGETHER, _("together"))],
        widget=forms.Select(attrs={"class": "form-select", "data-price-for": ""}),
        label=_("Price each or together"),
    )

    def clean(self):
        data = super().clean()
        if not self.errors and not (data["category"] or data["description"].strip()):
            self.add_error("category", _("Choose what it is, or describe it."))
        return data

    def get_items(self):
        """What to fill in for every single instrument on this line."""
        data = self.cleaned_data
        numbers = range(data["quantity"])
        prices = dict.fromkeys(numbers, data["price"])
        if data["price"] is not None and data["price_for"] == self.TOGETHER:
            prices = divide(data["price"], dict.fromkeys(numbers, 1))
        return [
            {
                "category": data["category"],
                "size": data["size"],
                "description": data["description"],
                "price": prices[number],
            }
            for number in numbers
        ]

    @classmethod
    def from_rows(cls, data, choices):
        """A form for every line that was filled in."""
        names = list(cls.base_fields)
        rows = [
            dict(zip(names, row))
            for row in zip(*(data.getlist(name) for name in names))
        ]
        return [
            cls(row, choices=choices)
            for row in rows
            if any(
                row[name].strip()
                for name in ("category", "size", "description", "price")
            )
        ]


class DeliveredItemForm(KindForm):
    """What was really delivered, which can be something else than what was ordered."""

    number = forms.CharField(required=False, max_length=255)

    def __init__(self, item, *args, **kwargs):
        self.item = item
        initial = {
            "category": item.category_id,
            "size": item.size_id,
            "description": item.description,
            "number": item.number,
        }
        super().__init__(*args, prefix=f"item-{item.pk}", initial=initial, **kwargs)

    def save(self):
        """Keep what was filled in, and remember what was ordered instead of it."""
        data, item = self.cleaned_data, self.item
        ordered = str(item)
        item.category = data["category"]
        item.size = data["size"]
        item.description = data["description"]
        item.number = format_asset_name(data["number"])
        is_other_kind = {"category", "size"} & set(self.changed_data)
        if is_other_kind and ordered and not item.is_extra and not item.ordered_as:
            item.ordered_as = ordered
        if item.ordered_as == str(item):
            item.ordered_as = ""
        item.save()


class PurchaseInvoiceForm(forms.ModelForm):
    """What everything cost, according to the invoice and to the bank."""

    invoice_date = OptionalDateField(label=_("Date on the invoice or receipt"))
    paid_on = OptionalDateField(label=_("Paid on"))
    paid_amount = PriceField(label=_("Paid from the bank account, in euros"))
    extra_costs = PriceField(label=_("Shipping and other costs"))

    class Meta:
        model = Purchase
        fields = [
            "invoice_number",
            "invoice_date",
            "extra_costs",
            "prices_include_vat",
            "paid_on",
            "paid_amount",
        ]
        widgets = {
            "invoice_number": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "off"}
            ),
            "prices_include_vat": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
        }
        labels = {
            "prices_include_vat": _("These are prices including 21% VAT"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.items = [
            item
            for item in self.instance.items.select_related("category", "size", "asset")
            if not item.is_cancelled or item.price is not None
        ]
        for item in self.items:
            self.fields[f"price-{item.pk}"] = PriceField(
                initial=item.price, label=str(item)
            )
        del self.fields["paid_amount"].widget.attrs["data-price"]
        if not self.instance.is_foreign:
            del self.fields["paid_amount"]
        if self.instance.is_margin or self.instance.is_foreign:
            del self.fields["prices_include_vat"]

    def clean_extra_costs(self):
        return self.cleaned_data["extra_costs"] or 0

    def save(self, commit=True):
        purchase = super().save(commit)
        for item in self.items:
            name = f"price-{item.pk}"
            if name in self.data:
                item.price = self.cleaned_data[name]
                item.save(update_fields=["price"])
        return purchase
