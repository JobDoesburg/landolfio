from unittest import mock

from django.test import TestCase
from django.urls import reverse

from accounting.models import Contact
from moneybird.administration import Administration
from new_customers.models import NewCustomer


class NewCustomerRegistrationViewTest(TestCase):
    def setUp(self):
        self.data = {
            "first_name": "John",
            "last_name": "Doe",
            "address_1": "Street 1",
            "zip_code": "1234 AB",
            "city": "Nijmegen",
            "country": "NL",
            "phone": "0612345678",
            "email": "john@example.invalid",
            "wants_sepa_mandate": "",
            "description": "",
        }

    @mock.patch("accounting.models.Contact.push_to_moneybird")
    def test_moneybird_email_validation_error_is_shown_on_email_field(self, push):
        push.side_effect = Administration.InvalidData(
            422,
            {
                "send_invoices_to_email": [
                    "includes a domain which cannot receive emails"
                ],
                "send_estimates_to_email": [
                    "includes a domain which cannot receive emails"
                ],
            },
        )

        with self.assertNoLogs(level="ERROR"):
            response = self.client.post(
                reverse("new_customers:new-customer"), self.data
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["contact"].errors["email"],
            ["includes a domain which cannot receive emails"],
        )
        self.assertFalse(Contact.objects.exists())
        self.assertFalse(NewCustomer.objects.exists())

    @mock.patch("accounting.models.Contact.push_to_moneybird")
    def test_unmapped_moneybird_validation_error_is_logged(self, push):
        push.side_effect = Administration.InvalidData(422, {"unknown": ["invalid"]})

        with self.assertLogs(level="ERROR"):
            response = self.client.post(
                reverse("new_customers:new-customer"), self.data
            )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["contact"].errors)
        self.assertFalse(NewCustomer.objects.exists())
