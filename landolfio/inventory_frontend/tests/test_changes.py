from datetime import date, timedelta

from auditlog.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounting.models import Contact
from inventory.models.asset import Asset
from inventory.models.remarks import Remark
from inventory.models.status_change import StatusChange
from inventory_frontend.tests.base import FrontendTestCase
from inventory_frontend.views.changes import ChangeListView
from tickets.models import Ticket


class ChangeListTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.asset = self.create_asset("V11", location=self.shop, listing_price=100)
        self.other = self.create_asset("C5", category=self.cellos)
        LogEntry.objects.all().delete()

    def change(self, asset=None, **data):
        self.client.post(
            self.url("detail", (asset or self.asset).pk),
            {"action": "update_all", **data},
        )

    def make_older(self):
        """Let everything until now be from before there was a log."""
        old = timezone.now() - timedelta(days=100)
        Asset.objects.update(created_at=old)
        StatusChange.objects.update(created_at=old)
        Ticket.objects.update(date_created=old)
        Remark.objects.update(date=old.date())
        LogEntry.objects.all().delete()

    def get(self, **params):
        response = self.client.get(self.url("changes"), params)
        self.assertEqual(response.status_code, 200)
        return response

    def get_titles(self, **params):
        return [
            group["asset"].name if group["asset"] else group["title"]
            for group in self.get(**params).context["changes"]
        ]

    def test_shows_what_changed_and_by_whom(self):
        self.change(listing_price="250")
        response = self.get()
        group = response.context["changes"][0]
        self.assertEqual(group["asset"], self.asset)
        self.assertEqual(group["who"], "admin")
        self.assertEqual(group["source"], "")
        change = group["lines"][0]["changes"][0]
        self.assertEqual((change["old"], change["new"]), ("100.00", "250"))

    def test_changes_of_one_request_are_together(self):
        self.client.post(
            self.url("detail", self.asset.pk),
            {
                "action": "create_status_change",
                "new_status": "issued_loan",
                "status_date": "2026-06-01",
                "comments": "For a week",
            },
        )
        group = self.get().context["changes"][0]
        self.assertEqual(
            sorted(line["action"] for line in group["lines"]), ["added", "changed"]
        )
        self.assertContains(self.get(), "For a week")

    def test_filters(self):
        self.change(listing_price="250")
        self.change(self.other, listing_price="300")
        Ticket.objects.create(description="Broken string")
        Contact.objects.create(company_name="Shop")
        self.make_log_only()
        self.assertEqual(self.get_titles(kind="assets"), ["C5", "V11"])
        self.assertEqual(len(self.get_titles(kind="tickets")), 1)
        self.assertEqual(self.get_titles(kind="contacts"), ["Shop"])
        self.assertEqual(self.get_titles(kind="orders"), [])
        self.assertEqual(self.get_titles(kind="other"), [])
        self.assertEqual(self.get_titles(action="changed"), ["C5", "V11"])
        self.assertEqual(self.get_titles(user=self.user.pk), ["C5", "V11"])
        self.assertEqual(self.get_titles(asset=self.asset.pk), ["V11"])
        self.assertEqual(self.get_titles(q="v11 250"), ["V11"])
        self.assertEqual(self.get_titles(until="2020-01-01"), [])

    def make_log_only(self):
        """Leave out what is from before the log."""
        now = timezone.now()
        Asset.objects.update(created_at=now)
        StatusChange.objects.update(created_at=now)

    def test_invalid_filters_are_ignored(self):
        self.change(listing_price="250")
        self.make_log_only()
        titles = self.get_titles(
            kind="x", action="x", user="x", until="2026-02-31", asset="x", page="x"
        )
        self.assertEqual(titles, ["V11"])

    def test_deleted_asset_keeps_its_name(self):
        Remark.objects.create(asset=self.asset, remark="Nice sound")
        LogEntry.objects.all().delete()
        self.client.post(self.url("delete", self.asset.pk))
        response = self.get(action="removed")
        group = response.context["changes"][0]
        self.assertIn("V11", group["title"])
        self.assertIsNone(group["asset"])
        self.assertContains(response, "Nice sound")

    def test_deleted_ticket_has_no_link(self):
        ticket = Ticket.objects.create(description="Mistake")
        ticket.delete()
        group = self.get(action="removed").context["changes"][0]
        self.assertEqual(group["url"], "")

    def test_shows_what_was_added_before_the_log(self):
        self.asset.create_status_change(
            "issued_rent", date(2026, 3, 1), comments="To Clara"
        )
        Remark.objects.create(asset=self.other, remark="Nice sound")
        Ticket.objects.create(description="Broken string", created_by=self.user)
        self.make_older()
        self.change(listing_price="250")
        response = self.get()
        self.assertEqual(response.context["changes"][0]["who"], "admin")
        self.assertContains(response, "To Clara")
        self.assertContains(response, "Nice sound")
        self.assertContains(response, "Broken string")
        self.assertContains(response, "change-note", count=1)
        older = [group for group in response.context["changes"] if "day" in group]
        days = [group["day"] for group in older]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertIn(date(2026, 3, 1), days)
        self.assertNotContains(self.get(action="changed"), "To Clara")
        self.assertEqual(len(self.get_titles(user=self.user.pk)), 2)
        self.assertEqual(set(self.get_titles(q="clara")), {"V11"})
        self.assertEqual(set(self.get_titles(asset=self.other.pk)), {"C5"})

    def test_pages_continue_in_what_is_from_before_the_log(self):
        self.make_older()
        for price in range(1, 4):
            self.change(listing_price=str(price))
        everything = self.get().context["changes"]
        size, ChangeListView.paginate_by = ChangeListView.paginate_by, 2
        self.addCleanup(setattr, ChangeListView, "paginate_by", size)
        count = self.get().context["page_obj"].paginator.num_pages
        lines = []
        ids = []
        notes = 0
        for page in range(1, count + 1):
            response = self.client.get(
                self.url("changes"),
                {"page": page},
                headers={"HX-Request": "true", "HX-Target": "list-next"},
            )
            self.assertTemplateUsed(response, "partials/change_items.html")
            self.assertTemplateNotUsed(response, "changes.html")
            notes += response.content.count(b"change-note")
            for group in response.context["changes"]:
                lines += group["lines"]
                ids.append(group["id"])
                self.assertContains(response, f'id="{group["id"]}"', count=1)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(notes, 1)
        self.assertEqual(
            lines, [line for group in everything for line in group["lines"]]
        )

    def test_more_assets_take_no_more_queries(self):
        self.change(listing_price="1")
        with CaptureQueriesContext(connection) as few:
            self.get(action="changed")
        for number in range(5):
            asset = self.create_asset(f"B{number}")
            self.change(asset, listing_price="2")
        with CaptureQueriesContext(connection) as many:
            self.assertEqual(len(self.get_titles(action="changed")), 6)
        self.assertEqual(len(few), len(many))

    def test_only_with_permission(self):
        user = get_user_model().objects.create_user("emma", password="password")
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url("changes")).status_code, 403)
        self.assertNotContains(
            self.client.get(self.url("dashboard")), self.url("changes")
        )
        user.user_permissions.add(
            Permission.objects.get(
                codename="view_logentry", content_type__app_label="auditlog"
            )
        )
        self.get()
        self.assertContains(self.client.get(self.url("dashboard")), self.url("changes"))
