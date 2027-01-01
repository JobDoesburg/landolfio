from datetime import date, timedelta
from unittest import mock

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounting.models import Contact, Invoice, Subscription
from assistant.checks import get_open_problems, update_problems
from assistant.claude import AssistantError
from assistant.models import Problem
from assistant.tasks import check_for_problems
from inventory.models.asset import Asset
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


class DepositTest(CheckTestCase):
    def add_invoice(self, contact, deposit, unpaid=0, days_ago=100):
        Invoice.objects.create(
            moneybird_id=Invoice.objects.count() + 1,
            version=1,
            contact_moneybird_id=contact.moneybird_id,
            date=timezone.localdate() - timedelta(days=days_ago),
            deposit=deposit,
            unpaid=unpaid,
        )

    def test_deposit_is_not_returned(self):
        self.add_invoice(self.clara, 100)
        self.add_invoice(self.clara, 0, unpaid=12.5)
        self.add_invoice(self.robert, 100)
        self.add_invoice(self.robert, -100)
        self.assertEqual(self.find(), [("unreturned_deposit", [])])
        problem = Problem.objects.get()
        self.assertEqual(problem.details["contact"], self.clara.pk)
        self.assertIn("100", problem.description)
        self.assertIn("12", problem.description)
        self.add_invoice(self.clara, -100)
        self.assertEqual(self.find(), [])

    def test_renters_and_new_customers_are_left_out(self):
        self.rent_out(self.create_asset("V1"), self.clara)
        subscription = self.subscribe("V1")
        self.add_invoice(self.clara, 100)
        self.add_invoice(self.robert, 100, days_ago=3)
        self.assertEqual(self.find(), [])
        subscription.end_date = timezone.localdate() - timedelta(days=1)
        subscription.save()
        kinds = [kind for kind, _assets in self.find()]
        self.assertEqual(kinds, ["without_subscription"])


class CheckTest(CheckTestCase):
    def test_everything_is_right(self):
        violin = self.create_asset("V1")
        self.rent_out(violin, self.clara)
        self.subscribe("V1")
        self.create_asset("V2")
        self.assertEqual(self.find(), [])

    def test_different_disposal(self):
        for number, (name, status, disposal) in enumerate(
            [
                ("V1", "sold", None),
                ("V2", "available", "divested"),
                ("V3", "sold", "out_of_use"),
                ("V4", "sold", "divested"),
                ("V5", "amortized", "out_of_use"),
                ("V6", "available", ""),
            ]
        ):
            moneybird_id = number + 1
            self.create_asset(
                name, status, moneybird_asset_id=moneybird_id, disposal=disposal
            )
        self.create_asset("V7", "sold")
        self.assertCountEqual(
            self.find(), [("different_disposal", [name]) for name in ("V1", "V2", "V3")]
        )
        texts = [problem.description for problem in get_open_problems()]
        self.assertIn(
            "V1 heeft de status verkocht, maar is op Moneybird niet afgestoten.", texts
        )
        self.assertIn(
            "V3 heeft de status verkocht, maar is op Moneybird afgestoten met als "
            "reden: buiten gebruik.",
            texts,
        )
        Asset.objects.filter(name="V1").update(disposal="divested")
        self.assertEqual(len(self.find()), 2)

    @override_settings(ASSISTANT_AUTOMATIC_TICKETS=True)
    def test_no_automatic_tickets_for_different_disposals(self):
        self.create_asset("V1", "sold", moneybird_asset_id=1)
        update_problems()
        Problem.objects.update(first_seen=timezone.now() - timedelta(days=2))
        check_for_problems.call()
        self.assertEqual(len(get_open_problems()), 1)
        self.assertFalse(Ticket.objects.exists())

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

    def test_subscription_that_still_has_to_start(self):
        self.rent_out(self.create_asset("V1"), self.clara)
        self.create_asset("V2").create_status_change("issued_rent", date(2026, 2, 20))
        next_week = timezone.localdate() + timedelta(days=7)
        subscription = self.subscribe("V1, V2", start_date=next_week)
        self.assertEqual(self.find(), [])
        subscription.contact = self.robert
        subscription.save()
        self.assertEqual(self.find(), [("without_subscription", ["V1"])])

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
            reverse("assistant:problem", args=[problem.pk]),
            {"action": "solve", "solution": problem.details["solution"]["text"]},
        )
        ticket.refresh_from_db()
        self.assertTrue(ticket.closed)
        self.assertEqual(self.find(), [])


class SolutionTest(CheckTestCase):
    def get_solution(self):
        update_problems()
        return get_open_problems().get().details["solution"]

    def solve(self, text):
        return self.client.post(
            reverse("assistant:problem", args=[Problem.objects.get().pk]),
            {"action": "solve", "solution": text},
            follow=True,
        )

    def test_rent_out(self):
        self.create_asset("V1")
        self.subscribe("V1")
        text = self.get_solution()["text"]
        page = self.client.get(reverse("assistant:problems"))
        self.assertContains(page, 'value="solve"')
        self.solve(text)
        asset = Asset.objects.get(name="V1")
        self.assertEqual(asset.current_status, "issued_rent")
        change = asset.status_changes.latest("status_date")
        self.assertEqual(
            (change.contact, change.status_date), (self.clara, date(2026, 2, 20))
        )
        self.assertEqual(self.find(), [])

    def test_only_what_was_shown(self):
        asset = self.create_asset("V1")
        subscription = self.subscribe("V1")
        text = self.get_solution()["text"]
        subscription.contact = self.robert
        subscription.save()
        self.solve(text)
        self.assertEqual(Asset.objects.get(pk=asset.pk).current_status, "available")

    def test_forgotten_subscription(self):
        asset = self.create_asset("V1")
        self.subscribe("V1")
        self.rent_out(asset, self.clara)
        asset.create_status_change("available", date(2026, 3, 1))
        solution = self.get_solution()
        self.assertIsNone(solution["tool"])
        self.solve(solution["text"])
        self.assertEqual(self.find(), [("not_rented", ["V1"])])

    def test_subscription_ended(self):
        self.rent_out(self.create_asset("V1"), self.clara)
        self.assertIsNone(self.get_solution())
        self.subscribe("V1", end_date=date(2026, 3, 1))
        self.solve(self.get_solution()["text"])
        self.assertEqual(Asset.objects.get(name="V1").current_status, "available")
        self.assertEqual(self.find(), [])

    def test_other_renter(self):
        self.rent_out(self.create_asset("V1"), self.robert)
        subscription = self.subscribe("V1", start_date=date(2026, 3, 1))
        self.assertIsNone(self.get_solution())
        self.clara.last_name = "Wieck"
        self.clara.save()
        self.assertEqual(self.get_solution()["arguments"]["contact"], self.clara.pk)
        subscription.start_date = date(2026, 1, 1)
        subscription.save()
        self.assertIsNone(self.get_solution()["tool"])

    def test_nothing_when_it_is_not_clear(self):
        self.create_asset("V1", status="sold")
        self.subscribe("V1")
        self.assertIsNone(self.get_solution())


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
