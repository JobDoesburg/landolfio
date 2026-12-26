from django.urls import path

from .views import InstrumentCheckView, NewRentalCustomerRegistrationView

app_name = "new_rental_customers"

urlpatterns = [
    path(
        "new/",
        NewRentalCustomerRegistrationView.as_view(),
        name="new-rental-customer",
    ),
    path("instruments/", InstrumentCheckView.as_view(), name="instrument-check"),
]
