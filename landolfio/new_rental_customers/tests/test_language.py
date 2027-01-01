from unittest import mock

from django.core import mail
from django.urls import reverse
from django.utils import translation

from accounting.models import Contact
from moneybird.administration import Administration
from new_customers.services import send_sepa_mandate_request
from new_rental_customers.models import NewRentalCustomer
from new_rental_customers.services import set_agreement_language
from new_rental_customers.tests.test_registration import RegistrationFormTestCase

GERMAN = {"accept-language": "de-DE,de;q=0.9,en;q=0.8"}


def get_workflow(pk, **kwargs):
    return {
        "id": pk,
        "type": "EstimateWorkflow",
        "name": "Mietvertrag",
        "active": True,
        "language": "de",
    } | kwargs


class LanguageTest(RegistrationFormTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(translation.activate, translation.get_language())
        patcher = mock.patch(
            "new_rental_customers.services.get_moneybird_administration"
        )
        self.administration = patcher.start().return_value
        self.addCleanup(patcher.stop)
        self.workflows = [get_workflow("1"), get_workflow("2", language="nl")]
        self.estimate_workflow = None
        self.administration.get.side_effect = lambda path: (
            self.workflows
            if path == "workflows"
            else {"estimate_workflow_id": self.estimate_workflow}
        )

    def test_language_of_the_browser(self):
        for header, text in (
            ("de-AT", "Haben Sie ein Instrument"),
            ("en-GB", "Did you get an instrument"),
            ("nl", "instrument"),
            ("fr,en;q=0.5", "Did you get an instrument"),
        ):
            with self.subTest(header=header):
                response = self.client.get(
                    self.url, headers={"accept-language": header}
                )
                self.assertContains(response, text)

    def test_choose_a_language(self):
        url = self.url + "?instruments=C12"
        response = self.client.post(
            reverse("set_language"),
            {"language": "de", "next": url},
            headers={"accept-language": "nl"},
        )
        self.assertRedirects(response, url)
        self.assertEqual(response.cookies["django_language"]["path"], "/customer/")
        response = self.client.get(url, headers={"accept-language": "nl"})
        self.assertContains(response, "Haben Sie ein Instrument")
        self.assertContains(response, 'value="C12"')

    def test_country_is_only_filled_in_for_dutch(self):
        for header, country in (("nl", "NL"), ("en", ""), ("de", "")):
            with self.subTest(header=header):
                response = self.client.get(
                    self.url, headers={"accept-language": header}
                )
                field = response.context["contact"]["country"]
                self.assertEqual(field.value() or "", country)
        self.assertContains(response, "Land auswählen")
        self.assertContains(response, "Niederlande")

        response = self.client.post(
            self.url, self.data | {"country": ""}, headers=GERMAN
        )
        self.assertIn("country", response.context["contact"].errors)
        self.assertFalse(Contact.objects.exists())

    def test_register_in_german(self):
        response = self.client.post(
            self.url, self.data | {"country": "DE"}, headers=GERMAN
        )
        renter = NewRentalCustomer.objects.get()
        self.assertEqual(renter.language, "de")
        self.assertEqual(renter.contact.country, "DE")
        self.assertContains(
            self.client.get(response.url, headers=GERMAN), "Vielen Dank"
        )
        to_us, to_customer = mail.outbox
        self.assertIn("Nieuwe huurder", to_us.subject)
        self.assertIn("Ihre Anmeldung", to_customer.subject)
        self.assertIn("Guten Tag John", to_customer.body)
        self.administration.patch.assert_called_once_with(
            renter.contact.get_moneybird_path(),
            {"contact": {"estimate_workflow_id": "1"}},
        )

        send_sepa_mandate_request(renter)
        self.assertIn("Lastschrift", mail.outbox[2].subject)

    def test_agreement_language(self):
        renter = NewRentalCustomer(
            language="de",
            wants_reduced_liability=False,
            contact=Contact(first_name="John", moneybird_id=5),
        )
        for workflows, current, language, is_set in (
            ([get_workflow("1")], None, "de", True),
            ([get_workflow("1")], None, "nl", False),
            ([get_workflow("1")], None, "", False),
            ([get_workflow("1")], "7", "de", False),
            ([get_workflow("1"), get_workflow("3")], None, "de", False),
            ([get_workflow("1", active=False)], None, "de", False),
            ([get_workflow("1", type="InvoiceWorkflow")], None, "de", False),
        ):
            with self.subTest(workflows=workflows, current=current, language=language):
                self.administration.patch.reset_mock()
                self.workflows, self.estimate_workflow = workflows, current
                renter.language = language
                set_agreement_language(renter)
                self.assertEqual(self.administration.patch.called, is_set)

    def test_agreement_for_reduced_liability(self):
        normal, reduced = get_workflow("1"), get_workflow("2", name="Huur (AASA)")
        for workflows, wants_reduced, expected in (
            ([normal, reduced], False, "1"),
            ([normal, reduced], True, "2"),
            ([normal], True, None),
            ([reduced], False, None),
        ):
            with self.subTest(workflows=workflows, wants_reduced=wants_reduced):
                self.administration.patch.reset_mock()
                self.workflows = workflows
                set_agreement_language(
                    NewRentalCustomer(
                        language="de",
                        wants_reduced_liability=wants_reduced,
                        contact=Contact(first_name="John", moneybird_id=5),
                    )
                )
                calls = self.administration.patch.call_args_list
                chosen = [
                    call.args[1]["contact"]["estimate_workflow_id"] for call in calls
                ]
                self.assertEqual(chosen, [expected] if expected else [])

    def test_registration_works_when_moneybird_fails(self):
        self.administration.get.side_effect = Administration.Unauthorized(401)
        with self.assertLogs(level="ERROR"):
            self.client.post(self.url, self.data, headers=GERMAN)
        self.assertEqual(NewRentalCustomer.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 2)
