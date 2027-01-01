import logging

from django.http import JsonResponse
from django.views import View

from inventory.numbers import find_assets_by_number
from new_customers.views import NewCustomerRegistrationView
from new_rental_customers.forms import NewRentalCustomerForm
from new_rental_customers.models import NewRentalCustomer
from new_rental_customers.services import get_initial_rental, set_agreement_language


class NewRentalCustomerRegistrationView(NewCustomerRegistrationView):
    model = NewRentalCustomer
    form_class = NewRentalCustomerForm
    template_name = "register-rental-customer.html"

    def get_initial(self):
        return super().get_initial() | get_initial_rental(self.request.GET)

    def registered(self, obj, is_new=True):
        if is_new:
            try:
                set_agreement_language(obj)
            except Exception as e:
                logging.error(e)
        return super().registered(obj, is_new)


class InstrumentCheckView(View):
    """Tell a customer which instruments belong to the numbers that they typed."""

    def get(self, request):
        assets, unknown = find_assets_by_number(request.GET.get("numbers", "")[:200])
        return JsonResponse(
            {
                "found": [
                    {
                        "name": asset.name,
                        "description": " ".join(
                            str(part)
                            for part in (
                                asset.category and asset.category.name_singular,
                                asset.size,
                            )
                            if part
                        ),
                    }
                    for asset in assets[:10]
                ],
                "unknown": unknown[:10],
            }
        )
