from datetime import date

from auditlog.models import LogEntry
from django.test import RequestFactory
from django.urls import reverse

from accounting.models import Contact
from audit.middleware import current_request
from inventory.models.asset import Asset
from inventory.models.asset_property import AssetProperty
from inventory.models.attachment import Attachment
from inventory.models.remarks import Remark
from inventory_frontend.tests.base import FrontendTestCase
from tickets.models import Ticket

Action = LogEntry.Action


class AuditTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.asset = self.create_asset(
            "V11", location=self.shop, location_nr=3, listing_price=100
        )
        LogEntry.objects.all().delete()

    def get_entry(self, instance, action=Action.UPDATE):
        return LogEntry.objects.get_for_object(instance).get(action=action)

    def post(self, action, **data):
        return self.client.post(
            self.url("detail", self.asset.pk), {"action": action, **data}
        )

    def test_change_on_the_website(self):
        self.post("update_all", listing_price="250")
        entry = self.get_entry(self.asset)
        self.assertEqual(entry.changes, {"listing_price": ["100.00", "250"]})
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.actor_email, self.user.email)
        self.assertEqual(
            entry.additional_data["path"], self.url("detail", self.asset.pk)
        )

    def test_saving_without_a_change_is_not_logged(self):
        self.asset.refresh_from_db()
        self.asset.save()
        self.assertFalse(LogEntry.objects.exists())

    def test_deleted_remark_can_be_read_back(self):
        remark = Remark.objects.create(asset=self.asset, remark="Crack in the top")
        self.post("delete_remark", remark_id=remark.pk)
        entry = LogEntry.objects.get(action=Action.DELETE)
        self.assertEqual(entry.changes["remark"], ["Crack in the top", "None"])
        self.assertEqual(entry.additional_data["asset"], str(self.asset.pk))
        self.assertEqual(entry.actor, self.user)

    def test_location_that_is_lost_with_a_status(self):
        self.asset.create_status_change("sold", date(2026, 2, 1))
        self.asset.refresh_from_db()
        self.assertIsNone(self.asset.location)
        self.assertEqual(
            self.get_entry(self.asset).changes,
            {"location": [str(self.shop.pk), "None"], "location_nr": ["3", "None"]},
        )

    def test_deleting_an_asset_keeps_everything_that_belonged_to_it(self):
        pk = self.asset.pk
        prop = AssetProperty.objects.create(name="Maker")
        prop.categories.add(self.violins)
        self.asset.property_values.create(property=prop, value="Stradivarius")
        Remark.objects.create(asset=self.asset, remark="Nice sound")
        Attachment.objects.create(asset=self.asset, attachment="photo.jpg")
        LogEntry.objects.all().delete()
        self.client.post(self.url("delete", pk))
        entries = LogEntry.objects.filter(action=Action.DELETE)
        self.assertCountEqual(
            [entry.content_type.model for entry in entries],
            ["asset", "assetpropertyvalue", "attachment", "remark", "statuschange"],
        )
        self.assertEqual(len({entry.cid for entry in entries}), 1)
        response = self.client.get(
            reverse("admin:auditlog_logentry_changelist"), {"asset": pk}
        )
        self.assertContains(response, "Stradivarius")
        self.assertContains(response, "Nice sound")

    def test_only_our_own_fields_are_logged(self):
        asset = Asset.objects.create(
            name="V12", collection=self.collection, moneybird_data={"id": 1}
        )
        self.assertEqual(
            self.get_entry(asset, Action.CREATE).changes.keys()
            & {"moneybird_data", "remarks", "attachments", "updated_at"},
            set(),
        )

    def test_ticket_assets(self):
        ticket = Ticket.objects.create(description="Repair")
        entries = LogEntry.objects.get_for_object(ticket)
        self.assertEqual([e.action for e in entries], [Action.CREATE])
        ticket.assets.add(self.asset)
        self.assertEqual(
            self.get_entry(ticket).changes["assets"]["objects"], [str(self.asset)]
        )

    def test_bank_account_is_masked(self):
        contact = Contact.objects.create(
            company_name="Shop", sepa_iban="NL91ABNA0417164300"
        )
        old, new = self.get_entry(contact, Action.CREATE).changes["sepa_iban"]
        self.assertTrue(new.startswith("*********"))
        self.assertNotIn("NL91", new)

    def test_user_with_a_token(self):
        request = RequestFactory().post("/mcp")
        request.log_id = "1"
        request.resource_owner = self.user
        token = current_request.set(request)
        self.addCleanup(current_request.reset, token)
        self.asset.listing_price = 5
        self.asset.save()
        self.assertEqual(self.get_entry(self.asset).actor, self.user)

    def test_outside_a_request(self):
        self.asset.listing_price = 5
        self.asset.save()
        entry = self.get_entry(self.asset)
        self.assertIsNone(entry.actor)
        self.assertIsNone(entry.additional_data)

    def test_visitor_without_an_account(self):
        self.client.logout()
        request = RequestFactory().post("/register")
        self.client.get("/")
        self.assertIsNone(current_request.get())
        request.log_id = "1"
        token = current_request.set(request)
        self.addCleanup(current_request.reset, token)
        self.asset.listing_price = 5
        self.asset.save()
        self.assertIsNone(self.get_entry(self.asset).actor)


class LogEntryAdminTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.list_url = reverse("admin:auditlog_logentry_changelist")
        self.asset = self.create_asset("V11", location=self.shop)
        self.other = self.create_asset("V110")

    def test_shows_readable_changes(self):
        self.asset.location = self.attic
        self.asset.save()
        response = self.client.get(self.list_url, {"asset": self.asset.pk})
        self.assertContains(response, "Shop → Attic")
        self.assertNotContains(response, "V110")

    def test_shows_tickets_and_searches(self):
        ticket = Ticket.objects.create(description="Something")
        ticket.assets.add(self.asset)
        ticket.assets.remove(self.asset)
        response = self.client.get(self.list_url, {"q": "Something"})
        self.assertEqual(response.context["cl"].result_count, 1)
        response = self.client.get(self.list_url, {"q": "V110"})
        self.assertNotContains(response, "violin V11<")

    def test_only_what_changed_at_once(self):
        self.client.post(
            self.url("detail", self.asset.pk),
            {"action": "update_all", "listing_price": "250"},
        )
        entry = LogEntry.objects.latest()
        response = self.client.get(self.list_url, {"cid": entry.cid})
        self.assertEqual(response.context["cl"].result_count, 1)

    def test_log_cannot_be_changed(self):
        entry = LogEntry.objects.first()
        for action in ("change", "delete"):
            url = reverse(f"admin:auditlog_logentry_{action}", args=[entry.pk])
            self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("admin:auditlog_logentry_add")).status_code, 403
        )

    def test_link_on_the_page_of_an_asset(self):
        response = self.client.get(self.url("detail", self.asset.pk))
        self.assertContains(response, f"{self.url('changes')}?asset={self.asset.pk}")
