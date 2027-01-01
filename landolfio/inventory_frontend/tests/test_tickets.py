from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounting.models import Contact
from inventory.models.asset import Asset
from inventory_frontend.tests.base import FrontendTestCase
from moneybird.administration import Administration
from new_customers.models import NewCustomer
from new_rental_customers.models import NewRentalCustomer
from tickets.models import Ticket, TicketType


class TicketTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        push = mock.patch("accounting.models.Contact.push_to_moneybird")
        self.push = push.start()
        self.addCleanup(push.stop)
        self.clara = Contact.objects.create(first_name="Clara", last_name="Schumann")
        self.violin = self.create_asset("V1")
        self.cello = self.create_asset("C2", category=self.cellos)
        self.repair = TicketType.objects.create(name="Repair")
        self.today = timezone.localdate()

    def create_renter(self, **kwargs):
        renter = NewRentalCustomer.objects.create(
            contact=self.clara, description="", **kwargs
        )
        renter.assets.set([self.violin])
        return renter

    def get_tickets(self, **params):
        response = self.client.get(self.url("tickets"), params)
        self.assertEqual(response.status_code, 200)
        return [ticket.pk for ticket in response.context["tickets"]]

    def test_list_filters(self):
        other = Ticket.objects.create(ticket_type=self.repair, description="Bridge")
        renter = self.create_renter(assigned_to=self.user)
        customer = NewCustomer.objects.create(contact=self.clara, description="")
        due = Ticket.objects.create(description="", date_due=self.today)
        postponed = Ticket.objects.create(
            description="", date_due=self.today + timedelta(days=1)
        )
        closed = Ticket.objects.create(description="", closed=True)

        self.assertEqual(self.get_tickets(), [due.pk, customer.pk, renter.pk, other.pk])
        self.assertEqual(self.get_tickets(state="postponed"), [postponed.pk])
        self.assertEqual(self.get_tickets(state="closed"), [closed.pk])
        self.assertEqual(self.get_tickets(kind="renter"), [renter.pk])
        self.assertEqual(self.get_tickets(kind="customer"), [customer.pk])
        self.assertEqual(self.get_tickets(kind="other"), [due.pk, other.pk])
        self.assertEqual(self.get_tickets(mine="1"), [renter.pk])
        self.assertEqual(self.get_tickets(q="clara v1"), [renter.pk])
        self.assertEqual(self.get_tickets(q=f"#{other.pk}"), [other.pk])
        self.assertEqual(self.get_tickets(q="nothing"), [])
        self.assertEqual(len(self.get_tickets(state="x", kind="y", page="z")), 4)

        response = self.client.get(self.url("tickets"))
        self.assertEqual([s["count"] for s in response.context["states"]], [4, 1, 1])
        self.assertEqual([k["count"] for k in response.context["kinds"]], [1, 1, 2])

    def test_sort(self):
        bach = Contact.objects.create(company_name="bach BV")
        tickets = [
            Ticket.objects.create(description="", contact=contact)
            for contact in (self.clara, None, bach)
        ]
        first, second, third = [ticket.pk for ticket in tickets]
        now = timezone.now()
        for age, pk in enumerate((second, third, first)):
            Ticket.objects.filter(pk=pk).update(
                date_created=now - timedelta(days=pk),
                date_updated=now - timedelta(days=age),
            )
        self.assertEqual(self.get_tickets(sort="created"), [third, second, first])
        self.assertEqual(self.get_tickets(sort="-created"), [first, second, third])
        self.assertEqual(self.get_tickets(sort="updated"), [first, third, second])
        self.assertEqual(self.get_tickets(sort="-updated"), [second, third, first])
        self.assertEqual(self.get_tickets(sort="name"), [third, first, second])
        self.assertEqual(self.get_tickets(sort="x"), [first, second, third])

    def test_filter_by_type(self):
        double = TicketType.objects.create(name="repair ")
        loan = TicketType.objects.create(name="Loan")
        first = Ticket.objects.create(description="", ticket_type=self.repair)
        second = Ticket.objects.create(description="", ticket_type=double)
        Ticket.objects.create(description="", ticket_type=loan)
        Ticket.objects.create(description="", ticket_type=loan, closed=True)
        params = {"type": "repair", "sort": "created"}
        self.assertEqual(self.get_tickets(**params), [first.pk, second.pk])
        self.assertEqual(len(self.get_tickets(type="x")), 3)

        response = self.client.get(self.url("tickets"), params)
        self.assertEqual(
            [(item["label"], item["count"]) for item in response.context["types"]],
            [("Loan", 1), ("Repair", 2)],
        )
        self.assertEqual([s["count"] for s in response.context["states"]], [2, 0, 0])

    def test_back_to_the_same_list(self):
        ticket = Ticket.objects.create(description="", ticket_type=self.repair)
        self.get_tickets(sort="created", type="repair", page=1)
        url = f"{self.url('tickets')}?sort=created&type=repair"
        response = self.client.get(ticket.get_absolute_url())
        self.assertEqual(response.context["tickets_url"], url)
        response = self.client.post(ticket.get_absolute_url(), {"action": "close"})
        self.assertRedirects(response, url)

    def test_list_grows_while_scrolling(self):
        for _number in range(65):
            Ticket.objects.create(description="", ticket_type=self.repair)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url("tickets"))
        self.assertLess(len(queries), 15)
        self.assertEqual(len(response.context["tickets"]), 60)
        self.assertContains(response, 'id="list-next"')
        response = self.client.get(
            self.url("tickets"),
            {"page": 2},
            headers={"HX-Request": "true", "HX-Target": "list-next"},
        )
        self.assertEqual(len(response.context["tickets"]), 5)
        self.assertNotContains(response, "<html")

    def test_detail_of_every_kind(self):
        renter = self.create_renter(rental_price="25.50", instrument_numbers="V1")
        customer = NewCustomer.objects.create(contact=self.clara, description="")
        other = Ticket.objects.create(description="<b>Bridge</b>")
        self.assertContains(self.client.get(renter.get_absolute_url()), "issued_rent")
        self.assertNotContains(
            self.client.get(customer.get_absolute_url()), "Ontvangen van"
        )
        self.assertContains(
            self.client.get(other.get_absolute_url()), "&lt;b&gt;Bridge&lt;/b&gt;"
        )
        self.assertEqual(self.client.get(self.url("ticket_detail", 0)).status_code, 404)

    def test_close_and_reopen(self):
        renter = self.create_renter()
        url = renter.get_absolute_url()
        response = self.client.post(url, {"action": "close"})
        self.assertRedirects(response, self.url("tickets"))
        renter.refresh_from_db()
        self.assertTrue(renter.closed)
        self.assertRedirects(self.client.get(self.url("ticket_update", renter.pk)), url)
        self.client.post(url, {"action": "assign", "assigned_to": self.user.pk})
        self.client.post(url, {"action": "reopen"})
        renter.refresh_from_db()
        self.assertFalse(renter.closed)
        self.assertIsNone(renter.date_closed)
        self.assertIsNone(renter.assigned_to)

    def test_postpone_and_assign(self):
        ticket = Ticket.objects.create(description="")
        url = ticket.get_absolute_url()
        self.client.post(url, {"action": "postpone", "date_due": "2099-01-02"})
        self.client.post(url, {"action": "postpone", "date_due": "2099-13-45"})
        self.client.post(url, {"action": "assign", "assigned_to": self.user.pk})
        self.client.post(url, {"action": "assign", "assigned_to": "999"})
        ticket.refresh_from_db()
        self.assertEqual(ticket.date_due, date(2099, 1, 2))
        self.assertEqual(ticket.assigned_to, self.user)
        self.client.post(url, {"action": "postpone", "date_due": ""})
        self.client.post(url, {"action": "assign", "assigned_to": ""})
        ticket.refresh_from_db()
        self.assertIsNone(ticket.date_due)
        self.assertIsNone(ticket.assigned_to)

    def test_moneybird_errors_are_shown(self):
        renter = self.create_renter()
        self.push.side_effect = Administration.InvalidData(422, "No valid address")
        response = self.client.post(
            renter.get_absolute_url(), {"action": "close"}, follow=True
        )
        self.assertContains(response, "No valid address")
        renter.refresh_from_db()
        self.assertFalse(renter.closed)
        response = self.client.post(
            self.url("ticket_update", renter.pk),
            {"contact_id": self.clara.pk, "description": "New"},
        )
        self.assertContains(response, "No valid address")
        renter.refresh_from_db()
        self.assertEqual(renter.description, "")

    def test_create_and_update(self):
        url = self.url("ticket_create", "other")
        response = self.client.get(url, {"asset": "V1"})
        self.assertEqual(
            [asset.name for asset in response.context["form"].chosen_assets], ["V1"]
        )
        data = {
            "ticket_type": self.repair.pk,
            "contact_id": self.clara.pk,
            "contact_name": "Clara Schumann",
            "assets": [self.violin.pk, self.cello.pk],
            "description": "Two bridges",
            "date_due": "",
        }
        response = self.client.post(url, data)
        ticket = Ticket.objects.get()
        self.assertRedirects(response, ticket.get_absolute_url())
        self.assertEqual(ticket.created_by, self.user)
        self.assertEqual(ticket.contact, self.clara)
        self.assertCountEqual(ticket.assets.all(), [self.violin, self.cello])

        url = self.url("ticket_update", ticket.pk)
        self.assertContains(self.client.get(url), str(self.violin.pk))
        self.client.post(
            url,
            data
            | {"assets": [], "description": "V1", "contact_id": "", "contact_name": ""},
        )
        ticket.refresh_from_db()
        self.assertFalse(ticket.assets.exists())
        self.assertIsNone(ticket.contact)
        response = self.client.post(url, data | {"contact_id": "", "assets": ["x"]})
        self.assertEqual(
            set(response.context["form"].errors), {"contact_name", "assets"}
        )

    def test_instruments_in_the_text_are_found_for_a_new_ticket(self):
        self.client.post(self.url("ticket_create", "other"), {"description": "Fix V1"})
        self.assertEqual(Ticket.objects.get().assets.get(), self.violin)
        added = self.create_asset("V2")
        ticket = Ticket.objects.create(description="Strings for V2, please.")
        self.assertEqual(ticket.assets.get(), added)

    def test_known_customer_becomes_a_renter(self):
        url = self.url("ticket_create", "renter")
        response = self.client.post(url, {"description": ""})
        self.assertIn("contact_name", response.context["form"].errors)
        self.client.post(
            url,
            {
                "contact_id": self.clara.pk,
                "assets": [self.violin.pk],
                "rental_price": "25.50",
                "date_received": "2026-12-01",
            },
        )
        renter = NewRentalCustomer.objects.get()
        self.assertEqual(renter.ticket_type.name, "Nieuwe huurder")
        self.assertEqual(renter.date_received, date(2026, 12, 1))
        self.assertFalse(renter.wants_sepa_mandate)
        self.assertEqual(
            self.client.get(self.url("ticket_update", renter.pk)).status_code, 200
        )

    @mock.patch("new_customers.views.send_new_customer_notification")
    def test_register_a_new_renter(self, notify):
        url = self.url("ticket_register", "renter")
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, {"first_name": "Robert"})
        self.assertIn("last_name", response.context["contact"].errors)
        response = self.client.post(
            url,
            {
                "first_name": "Robert",
                "last_name": "Schumann",
                "address_1": "Street 1",
                "zip_code": "1234 AB",
                "city": "Nijmegen",
                "country": "NL",
                "phone": "0612345678",
                "email": "robert@example.com",
                "instrument_numbers": "V1, C2",
                "date_received": "2026-12-01",
            },
        )
        renter = NewRentalCustomer.objects.get()
        self.assertRedirects(response, renter.get_absolute_url())
        self.assertEqual(renter.contact.first_name, "Robert")
        self.assertEqual(renter.created_by, self.user)
        self.assertCountEqual(renter.assets.all(), [self.violin, self.cello])
        notify.assert_not_called()
        for name in ("ticket_register", "ticket_create"):
            self.assertEqual(self.client.get(self.url(name, "x")).status_code, 404)
        self.assertEqual(
            self.client.get(self.url("ticket_register", "other")).status_code, 404
        )

    def test_rent_out_from_the_ticket(self):
        renter = self.create_renter(date_received=date(2026, 12, 1))
        url = renter.get_absolute_url()
        context = self.client.get(url).context
        response = self.client.post(
            self.url("bulk_update"),
            {
                "action": "status",
                "asset_ids": context["to_rent_ids"],
                "new_status": context["rent_status"],
                "contact_id": self.clara.pk,
                "contact_name": str(self.clara),
                "status_date": "2026-12-01",
                "next": url,
            },
        )
        self.assertRedirects(response, url)
        violin = Asset.objects.get(pk=self.violin.pk)
        self.assertEqual(violin.current_status, "issued_rent")
        self.assertEqual(self.client.get(url).context["to_rent"], [])

    def test_mandate_link(self):
        renter = self.create_renter(wants_sepa_mandate=True)
        url = renter.get_absolute_url()
        with mock.patch(
            "accounting.models.Contact.get_payments_mandate_url",
            return_value="https://example.com/mandate",
        ) as get_url:
            self.client.post(url, {"action": "mandate_link"})
            get_url.assert_not_called()
            Contact.objects.filter(pk=self.clara.pk).update(moneybird_id=12)
            response = self.client.post(url, {"action": "mandate_link"})
            self.assertContains(response, "https://example.com/mandate")
            get_url.side_effect = Administration.NotFound(404, "Gone")
            response = self.client.post(url, {"action": "mandate_link"}, follow=True)
            self.assertContains(response, "Gone")

    def test_only_for_staff(self):
        ticket = Ticket.objects.create(description="")
        urls = [
            self.url("tickets"),
            ticket.get_absolute_url(),
            self.url("ticket_update", ticket.pk),
            self.url("ticket_create", "other"),
            self.url("ticket_register", "renter"),
        ]
        self.client.cookies["customer_mode"] = "true"
        for url in urls:
            self.assertRedirects(self.client.get(url), self.url("list"))
        self.client.logout()
        for url in urls:
            self.assertIn("/accounts/login/", self.client.get(url).url)

    def test_dashboard_shows_open_tickets(self):
        Ticket.objects.create(description="Bridge")
        Ticket.objects.create(description="", date_due=self.today + timedelta(days=9))
        response = self.client.get(self.url("dashboard"))
        self.assertEqual(response.context["ticket_count"], 1)
        self.assertContains(response, self.url("tickets"))

    def test_inactive_people_cannot_get_tickets(self):
        former = get_user_model().objects.create_user("former", is_active=False)
        ticket = Ticket.objects.create(description="")
        self.client.post(
            ticket.get_absolute_url(), {"action": "assign", "assigned_to": former.pk}
        )
        ticket.refresh_from_db()
        self.assertIsNone(ticket.assigned_to)
