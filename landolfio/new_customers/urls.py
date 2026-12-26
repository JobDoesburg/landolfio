from django.urls import path

from .views import NewCustomerRegistrationView, RegisteredView

app_name = "new_customers"

urlpatterns = [
    path(
        "new/",
        NewCustomerRegistrationView.as_view(),
        name="new-customer",
    ),
    path("new/done/", RegisteredView.as_view(), name="registered"),
]
