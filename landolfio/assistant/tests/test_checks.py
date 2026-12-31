from datetime import date, timedelta
from unittest import mock

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounting.models import Contact, Subscription
from assistant.checks import get_open_problems, update_problems
from assistant.claude import AssistantError
from assistant.models import Problem
from assistant.tasks import check_for_problems
from inventory.models.remarks import Remark
from inventory.subscriptions import link_subscriptions
from inventory_frontend.tests.base import FrontendTestCase
from mcp_server.tools import ToolError, call_tool
from moneybird.administration import Administration
from new_rental_customers.models import NewRentalCustomer
from tickets.models import Ticket


class CheckTestCase(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.clara = self.create_contact("Clara")
        self.robert = self.create_contact("Robert")

    def create_contact(self, name, **kwargs):
        pk = Contact.objects.count() + 1
        return Contact.objects.create(
            first_name=name, last_name="Schumann", moneybird_id=pk, **kwargs
        )

    def subscribe(self, reference, contact=None, **kwargs):
        subscription = Subscription.objects.create(
            reference=reference,
            contact=contact or self.clara,
            start_date=kwargs.pop("start_date", date(2026, 2, 20)),
            moneybird_id=Subscription.objects.count() + 1,
            **kwargs,
        )
        link_subscriptions()
        return subscription

    def rent_out(self, asset, contact):
        change = asset.create_status_change("issued_rent", date(2026, 2, 20))
        change.contact = contact
        change.save()

    def find(self):
        update_problems()
        return [(p.kind, p.details["assets"]) for p in get_open_problems()]


class CheckTest(CheckTestCase):
    def test_everything_is_right(self):
        violin = self.create_asset("V1")
        self.rent_out(violin, self.clara)
        self.subscribe("V1")
        self.create_asset("V2")
        self.assertEqual(self.find(), [])

    def test_subscription_but_not_rented(self):
        self.create_asset("VI1434")
        self.create_asset("V323", status="sold")
        subscription = self.subscribe("VI1434, V323")
        self.assertCountEqual(
            self.find(), [("not_rented", ["VI1434"]), ("not_rented", ["V323"])]
        )
        subscription.end_date = date(2026, 3, 1)
        subscription.save()
        self.assertEqual(self.find(), [])

    def test_rented_without_subscription(self):
        self.rent_out(self.create_asset("C188"), self.clara)
        self.assertEqual(self.find(), [("without_subscription", ["C188"])])
        self.assertIn("Clara Schumann", Problem.objects.get().description)

    def test_other_renter(self):
        self.rent_out(self.create_asset("V1"), self.robert)
        self.subscribe("V1")
        self.assertEqual(self.find(), [("other_renter", ["V1"])])

    def test_unknown_number(self):
        self.subscribe("V999")
        self.assertEqual(self.find(), [("unknown_numbers", [])])

    def test_contradicting_remark(self):
        bow = self.create_asset("V385")
        self.create_asset("V2").remarks.create(remark="Nieuwe snaren")
        remark = Remark.objects.create(asset=bow, remark="Verhuurd aan Habets")
        self.assertEqual(self.find(), [("contradicting_remark", ["V385"])])
        Remark.objects.filter(pk=remark.pk).update(date=date(2025, 1, 1))
        self.assertEqual(self.find(), [])

    def test_duplicate_contacts(self):
        self.create_contact("Johannes", email="a@example.invalid", zip_code="1234 AB")
        self.create_contact("Johannes", email="A@example.invalid", zip_code="1234AB")
        self.create_contact("Johannes", email="b@example.invalid")
        self.assertEqual(self.find(), [("duplicate_contact", [])])

    def test_processed_registration(self):
        violin = self.create_asset("V1")
        self.rent_out(violin, self.clara)
        self.subscribe("V1")
        ticket = NewRentalCustomer.objects.create(
            contact=self.clara, instrument_numbers="V1", date_received=date(2026, 2, 20)
        )
        self.assertEqual(self.find(), [("processed_registration", ["V1"])])
        problem = Problem.objects.get()
        self.client.post(
            reverse("assistant:problem", args=[problem.pk]), {"action": "close"}
        )
        ticket.refresh_from_db()
        self.assertTrue(ticket.closed)
        self.assertEqual(self.find(), [])


class TicketTest(CheckTestCase):
    def setUp(self):
        super().setUp()
        self.asset = self.create_asset("C188")
        self.rent_out(self.asset, self.clara)
        update_problems()
        self.problem = Problem.objects.get()

    def test_one_ticket_that_closes_when_it_is_solved(self):
        url = reverse("assistant:problem", args=[self.problem.pk])
        for _attempt in range(2):
            self.client.post(url, {"action": "ticket"})
        ticket = Ticket.objects.get()
        self.assertEqual(ticket.contact, self.clara)
        self.assertEqual([asset.name for asset in ticket.assets.all()], ["C188"])
        self.assertEqual(self.find(), [])
        self.subscribe("C188")
        update_problems()
        ticket.refresh_from_db()
        self.assertTrue(ticket.closed)

    def test_closed_ticket_does_not_come_back(self):
        call_tool(
            "create_problem_ticket",
            {"problem": self.problem.pk, "description": "Kijk na"},
            self.user,
        )
        Ticket.objects.get().close()
        self.assertEqual(self.find(), [])

    def test_dismiss(self):
        call_tool("dismiss_problem", {"problem": self.problem.pk}, self.user)
        self.assertEqual(self.find(), [])

    def test_list(self):
        response = self.client.get(reverse("assistant:problems"))
        self.assertContains(response, "C188")
        self.assertRedirects(
            self.client.post(reverse("assistant:problems")),
            reverse("assistant:problems"),
        )

    def test_only_with_permission(self):
        self.user.is_superuser = False
        self.user.save()
        with self.assertRaises(ToolError):
            call_tool("find_problems", {}, self.user)

    @override_settings(ASSISTANT_AUTOMATIC_TICKETS=True, ASSISTANT_ENABLED=True)
    def test_automatic_tickets(self):
        with mock.patch("assistant.tasks.investigate") as investigate:
            check_for_problems.call()
            self.assertFalse(Ticket.objects.exists())
            yesterday = timezone.now() - timedelta(days=2)
            Problem.objects.update(first_seen=yesterday)
            investigate.side_effect = AssistantError
            check_for_problems.call()
            check_for_problems.call()
        self.assertIn("C188", Ticket.objects.get().description)

    def test_no_automatic_tickets_by_default(self):
        Problem.objects.update(first_seen=timezone.now() - timedelta(days=2))
        check_for_problems.call()
        self.assertFalse(Ticket.objects.exists())


class InvoiceTest(CheckTestCase):
    def setUp(self):
        super().setUp()
        self.administration = mock.Mock(spec=Administration)
        patch = mock.patch(
            "mcp_server.tools.invoices.get_moneybird_administration",
            return_value=self.administration,
        )
        patch.start()
        self.addCleanup(patch.stop)

    def test_search(self):
        self.administration.get.return_value = [
            {"id": "5", "state": "late", "contact": {"company_name": "Orkest"}}
        ]
        arguments = {"contact": self.clara.pk, "states": ["late", "open"]}
        text = call_tool("search_invoices", arguments, self.user)[0]["text"]
        self.assertIn("Orkest", text)
        params = self.administration.get.call_args.kwargs["params"]
        self.assertEqual(
            params["filter"], f"contact_id:{self.clara.moneybird_id},state:late|open"
        )

    def test_errors(self):
        self.administration.get.side_effect = Administration.NotFound(404)
        with self.assertRaises(ToolError):
            call_tool("get_invoice", {"invoice": "5"}, self.user)
        with self.assertRaises(ToolError):
            call_tool("get_invoice", {"invoice": "../contacts"}, self.user)
        with self.assertRaises(ToolError):
            call_tool("search_invoices", {"period": "x,state:all"}, self.user)

    def test_subscriptions(self):
        self.create_asset("V1")
        self.subscribe("V1")
        self.subscribe("V1", end_date=date(2026, 3, 1))
        text = call_tool("search_subscriptions", {"running": True}, self.user)[0]
        self.assertIn('"count": 1', text["text"])
