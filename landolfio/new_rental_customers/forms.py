from django.forms import DateInput, TextInput
from django.utils.translation import gettext_lazy as _

from inventory.numbers import find_assets_by_number
from new_customers.forms import NewCustomerForm
from new_rental_customers.models import NewRentalCustomer


class NewRentalCustomerForm(NewCustomerForm):
    class Meta:
        model = NewRentalCustomer
        fields = [
            "instrument_numbers",
            "date_received",
            "affiliate_name",
            "wants_reduced_liability",
        ] + NewCustomerForm.Meta.fields
        widgets = NewCustomerForm.Meta.widgets | {
            "instrument_numbers": TextInput(
                attrs={
                    "autocomplete": "off",
                    "autocapitalize": "characters",
                    "spellcheck": "false",
                }
            ),
            "date_received": DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["instrument_numbers"].label = _(
            "Numbers of the instruments and bows"
        )
        self.fields["instrument_numbers"].help_text = _(
            "Put a comma in between, for example C123, CS45. You find the numbers on "
            "the instruments and bows, or on their labels."
        )
        self.fields["date_received"].label = _("Date received")
        self.fields["affiliate_name"].label = _("Received from")
        self.fields["affiliate_name"].help_text = _(
            "Only if you got the instruments from your teacher or another contact "
            "person."
        )
        self.fields["wants_reduced_liability"].initial = False
        self.fields["wants_reduced_liability"].label = _("Request reduced liability")
        self.fields["wants_reduced_liability"].help_text = _(
            "With reduced liability, your liability to material damages will be restricted to €50 per incident (with "
            "exception of bow hair, strings and bridges)."
        )

    def save(self, commit=True):
        instance = super().save(commit)
        if commit:
            instance.assets.set(find_assets_by_number(instance.instrument_numbers)[0])
        return instance
