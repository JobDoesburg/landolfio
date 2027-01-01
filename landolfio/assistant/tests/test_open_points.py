from django.urls import reverse
from django.utils import timezone

from accounting.models import Contact
from assistant.models import Conversation, Problem
from assistant.tests.test_assistant import AssistantTestCase, say, use
from new_rental_customers.models import NewRentalCustomer
from tickets.models import Ticket

QUESTION = "Zoek uit wat hier nog moet gebeuren"


class OpenPointsTest(AssistantTestCase):
    def setUp(self):
        super().setUp()
        self.clara = Contact.objects.create(first_name="Clara", moneybird_id=1)
        self.ticket = Ticket.objects.create(description="Borg", contact=self.clara)
        self.page = self.ticket.get_absolute_url()

    def add_problem(self, description, kind="unreturned_deposit", **details):
        fields = {"ticket": details.pop("ticket", None)}
        if details.pop("is_resolved", False):
            fields["resolved_at"] = timezone.now()
        return Problem.objects.create(
            kind=kind,
            key=description,
            description=description,
            first_seen=timezone.now(),
            details={"assets": [], "contact": None, "ticket": None} | details,
            **fields,
        )

    def open(self, page):
        return self.client.get(reverse("assistant:conversation"), {"page": page})

    def test_ticket(self):
        self.ticket.assets.add(self.violin)
        self.add_problem("Van de klant", contact=self.clara.pk)
        self.add_problem("Van de viool", assets=["V1"])
        self.add_problem("Van het ticket", ticket=self.ticket)
        self.add_problem("Van een ander", assets=["V2"], contact=self.clara.pk + 1)
        self.add_problem("Al opgelost", assets=["V1"], is_resolved=True)
        response = self.open(self.page)
        found = {problem.description for problem in response.context["open_points"]}
        self.assertEqual(found, {"Van de klant", "Van de viool", "Van het ticket"})
        self.assertContains(response, QUESTION)
        self.ask_claude.assert_not_called()

    def test_asset(self):
        self.add_problem("Opmerking", "contradicting_remark", assets=["V1"])
        response = self.open(self.violin.get_absolute_url())
        self.assertContains(response, "Opmerking")

    def test_what_the_page_checks_is_left_out(self):
        self.violin.create_status_change("issued_rent", timezone.localdate())
        self.add_problem("Zonder abonnement", "without_subscription", assets=["V1"])
        response = self.open(self.violin.get_absolute_url())
        self.assertEqual(response.context["open_points"], [])
        renter = NewRentalCustomer.objects.create(contact=self.clara)
        renter.assets.add(self.violin)
        response = self.open(renter.get_absolute_url())
        self.assertEqual(response.context["open_points"], [])

    def test_other_pages(self):
        for page in ("/new/tickets/", "", "//example.com/", "/new/tickets/999/"):
            with self.subTest(page=page):
                response = self.open(page)
                self.assertNotContains(response, QUESTION)
                self.assertContains(response, "data-assistant-example")

    def test_new_conversation_about_another_page(self):
        self.ask("Hoi", [say("Hallo")])
        first = self.conversation
        response = self.open(self.page)
        self.assertContains(response, "Hallo")
        self.assertContains(response, QUESTION)
        self.answers.append([say("Borg terugbetalen")])
        data = {"text": QUESTION, "new": "", "page": self.page}
        self.finish_new(self.post("ask", **data))
        conversation = Conversation.objects.latest("pk")
        self.assertEqual(conversation.previous, first)
        self.assertIn(f"(ticket {self.ticket.pk}, open)", str(self.requests[-1]))
        self.assertEqual(len(self.requests[-1]), 1)
        response = self.open(self.page)
        self.assertContains(response, "Borg terugbetalen")
        self.assertNotIn("subject", response.context)

    def finish_new(self, response):
        self.conversation = response.context["conversation"]
        return self.finish(response)

    def test_not_while_a_change_waits(self):
        self.ask("Zet erbij", [use("add_remark", number="V1", remark="Kras")])
        self.assertNotIn("subject", self.open(self.page).context)
