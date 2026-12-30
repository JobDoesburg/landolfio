from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounting.models import Contact
from mcp_server.tests.test_mcp import McpTestCase
from moneybird.administration import Administration
from new_rental_customers.models import NewRentalCustomer
from tickets.models import Ticket, TicketType


class TicketToolsTest(McpTestCase):
    def setUp(self):
        super().setUp()
        push = mock.patch("accounting.models.Contact.push_to_moneybird")
        self.push = push.start()
        self.addCleanup(push.stop)
        self.clara = Contact.objects.create(
            first_name="Clara", last_name="Schumann", phone="0612345678"
        )
        self.violin = self.create_asset("V1")
        self.cello = self.create_asset("C2", category=self.cellos)
        self.repair = TicketType.objects.create(name="Repair")

    def search(self, **arguments):
        result = self.call("search_tickets", **arguments)
        self.assertEqual(result["count"], len(result["tickets"]))
        return [ticket["id"] for ticket in result["tickets"]]

    def test_options(self):
        options = self.call("get_options")
        self.assertEqual(
            options["ticket_types"], [{"id": self.repair.pk, "name": "Repair"}]
        )
        self.assertEqual(options["users"], [{"id": self.user.pk, "name": "admin"}])

    def test_search(self):
        tomorrow = timezone.localdate() + timedelta(days=1)
        repair = Ticket.objects.create(description="Bridge of V1", contact=self.clara)
        renter = NewRentalCustomer.objects.create(
            description="", contact=self.clara, assigned_to=self.user
        )
        postponed = Ticket.objects.create(description="", date_due=tomorrow)
        closed = Ticket.objects.create(description="", closed=True)
        self.assertEqual(self.search(), [renter.pk, repair.pk])
        self.assertEqual(self.search(query="clara v1"), [repair.pk])
        self.assertEqual(self.search(kind="renter"), [renter.pk])
        self.assertEqual(self.search(assigned_to_me=True), [renter.pk])
        self.assertEqual(self.search(state="postponed"), [postponed.pk])
        self.assertEqual(self.search(state="closed"), [closed.pk])

    def test_search_query_count(self):
        Ticket.objects.create(description="V1", assigned_to=self.user)
        with CaptureQueriesContext(connection) as context:
            self.call("search_tickets")
        for _number in range(8):
            Ticket.objects.create(description="V1", assigned_to=self.user)
        with self.assertNumQueries(len(context.captured_queries)):
            self.call("search_tickets")

    def test_create(self):
        ticket = self.call(
            "create_ticket",
            ticket_type=self.repair.pk,
            description="New strings",
            assets=["v 1", "C2"],
            contact=self.clara.pk,
            assigned_to=self.user.pk,
        )
        self.assertEqual(ticket["kind"], "other")
        self.assertEqual(ticket["type"], "Repair")
        self.assertCountEqual(ticket["assets"], ["V1", "C2"])
        self.assertEqual(ticket["contact"]["phone"], "0612345678")
        self.assertEqual(ticket["assigned_to"], "admin")
        self.assertEqual(ticket["created_by"], "admin")
        self.assertEqual(self.call("get_ticket", id=ticket["id"]), ticket)
        timeline = self.call("get_asset", number="V1")["timeline"]
        self.assertIn(ticket["id"], [event.get("id") for event in timeline])

    def test_create_with_a_number_in_the_text(self):
        ticket = self.call("create_ticket", description="Strings of V1")
        self.assertEqual(ticket["assets"], ["V1"])

    def test_create_renter(self):
        details = {"kind": "renter", "rental_price": 25.5, "assets": ["V1"]}
        self.assertIn("contact", self.call_with_error("create_ticket", **details))
        ticket = self.call("create_ticket", contact=self.clara.pk, **details)
        self.assertEqual(ticket["kind"], "renter")
        self.assertEqual(ticket["rental_price"], "25.50")
        self.assertIs(ticket["wants_sepa_mandate"], True)
        self.push.side_effect = Administration.ServerError(500)
        with mock.patch(
            "accounting.models.Contact.is_synced_with_moneybird", False, create=True
        ):
            error = self.call_with_error(
                "create_ticket", contact=self.clara.pk, **details
            )
        self.assertIn("500", error)
        self.assertEqual(Ticket.objects.count(), 1)

    def test_create_wrongly(self):
        for arguments in (
            {"assets": ["V9"]},
            {"contact": 0},
            {"ticket_type": 0},
            {"assigned_to": 0},
            {"rental_price": 10},
            {"date_due": "tomorrow"},
        ):
            with self.subTest(arguments):
                self.call_with_error("create_ticket", description="", **arguments)
        self.assertFalse(Ticket.objects.exists())

    def test_update_only_what_is_given(self):
        colleague = get_user_model().objects.create_user("colleague")
        ticket = Ticket.objects.create(
            description="Bridge", ticket_type=self.repair, contact=self.clara
        )
        ticket.assets.set([self.violin])
        result = self.call(
            "update_ticket",
            id=ticket.pk,
            assigned_to=colleague.pk,
            date_due="2099-01-01",
        )
        self.assertEqual(result["description"], "Bridge")
        self.assertEqual(result["type"], "Repair")
        self.assertEqual(result["assets"], ["V1"])
        self.assertEqual(result["contact"]["id"], self.clara.pk)
        self.assertEqual(result["assigned_to"], "colleague")
        self.assertEqual(result["date_due"], "2099-01-01")
        result = self.call(
            "update_ticket", id=ticket.pk, contact=None, assets=["C2"], date_due=None
        )
        self.assertIsNone(result["contact"])
        self.assertIsNone(result["date_due"])
        self.assertEqual(result["assets"], ["C2"])

    def test_update_renter(self):
        renter = NewRentalCustomer.objects.create(
            description="", contact=self.clara, instrument_numbers="V1", rental_price=20
        )
        result = self.call("update_ticket", id=renter.pk, description="Called")
        self.assertEqual(result["instrument_numbers"], "V1")
        self.assertEqual(result["rental_price"], "20.00")
        self.assertIs(result["wants_reduced_liability"], True)
        self.call_with_error("update_ticket", id=renter.pk, ticket_type=self.repair.pk)

    def test_close_and_reopen(self):
        ticket = Ticket.objects.create(description="")
        result = self.call("update_ticket", id=ticket.pk, closed=True)
        self.assertTrue(result["closed"])
        self.assertIsNotNone(result["closed_at"])
        self.assertIn(
            "Reopen",
            self.call_with_error("update_ticket", id=ticket.pk, description=""),
        )
        result = self.call(
            "update_ticket", id=ticket.pk, closed=False, description="Again"
        )
        self.assertFalse(result["closed"])
        self.assertEqual(result["description"], "Again")

    def test_unknown_ticket(self):
        self.assertIn("999", self.call_with_error("get_ticket", id=999))

    def test_log(self):
        ticket = Ticket.objects.create(description="Old")
        with self.assertLogs("mcp_server.changes", "INFO") as logs:
            self.call("update_ticket", id=ticket.pk, description="New")
        self.assertIn('{"description": {"old": "Old", "new": "New"}}', logs.output[-1])
