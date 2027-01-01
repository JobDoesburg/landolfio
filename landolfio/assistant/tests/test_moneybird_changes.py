import json
from datetime import date
from io import BytesIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from PIL import Image

from accounting.models import Contact, Invoice, Subscription
from assistant.previews import make_preview
from assistant.tests.test_bookkeeping import LEDGER_ACCOUNTS
from inventory.models.attachment import Attachment
from inventory.models.remarks import Remark
from inventory_frontend.tests.base import FrontendTestCase
from mcp_server.tools import ToolError, call_tool
from moneybird.administration import Administration
from tickets.models import Ticket

TAX_RATES = [
    {"id": "21", "name": "21% btw"},
    {"id": "22", "name": "Geen btw"},
]
DEPOSIT = {
    "id": "11",
    "description": "Borg",
    "price": "100.0",
    "amount": "1 x",
    "ledger_account_id": "1",
    "tax_rate_id": "22",
}
NOTICE = {
    "description": "Opzegtermijn",
    "price": 20,
    "ledger_account": "Reparaties",
    "tax_rate": "21%",
}


class MoneybirdChangesTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.responses = {"ledger_accounts": LEDGER_ACCOUNTS, "tax_rates": TAX_RATES}
        self.administration = mock.Mock(spec=Administration)
        self.administration.get.side_effect = lambda path, params=None: self.respond(
            path
        )
        for module in (
            "mcp_server.tools.invoices",
            "mcp_server.tools.moneybird_changes",
            "accounting.models.contact",
        ):
            patch = mock.patch(
                f"{module}.get_moneybird_administration",
                return_value=self.administration,
            )
            patch.start()
            self.addCleanup(patch.stop)
        self.contact = Contact.objects.create(
            first_name="Clara",
            last_name="Schumann",
            moneybird_id=77,
            email="clara@example.com",
        )

    def respond(self, path):
        if path not in self.responses:
            raise Administration.NotFound(404)
        return self.responses[path]

    def call(self, name, **arguments):
        return json.loads(call_tool(name, arguments, self.user)[0]["text"])

    def preview(self, name, **arguments):
        preview = make_preview(name, arguments, self.user)
        self.administration.post.assert_not_called()
        self.administration.patch.assert_not_called()
        self.administration.delete.assert_not_called()
        return preview["subject"], [
            (row.get("old"), row["new"]) for row in preview["rows"]
        ]

    def add_invoice(self, **values):
        self.responses["sales_invoices/5"] = {
            "id": "5",
            "invoice_id": "2026-5",
            "state": "paid",
            "contact": {"company_name": "Orkest"},
            "details": [DEPOSIT],
        } | values

    def test_credit_the_deposit(self):
        self.add_invoice()
        arguments = {"invoice": "5", "credited_lines": ["11"], "lines": [NOTICE]}
        subject, rows = self.preview("create_draft_credit_invoice", **arguments)
        self.assertEqual(subject, "2026-5 · Orkest")
        self.assertEqual(rows[0], (None, "1 x × € 100.00 · Borg"))
        self.assertEqual(
            rows[1], (None, "1 × € 20.00 · Opzegtermijn · Reparaties · 21% btw")
        )
        self.administration.patch.side_effect = [
            {"id": "6", "state": "draft", "details": [DEPOSIT]},
            Administration.InvalidData(422, "no"),
        ]
        result = self.call("create_draft_credit_invoice", **arguments)
        first, second = self.administration.patch.call_args_list
        self.assertEqual(first.args, ("sales_invoices/5/duplicate_creditinvoice",))
        self.assertEqual(first.kwargs["data"], {"detail_ids": ["11"]})
        self.assertEqual(second.args, ("sales_invoices/6",))
        self.assertIn("without the extra lines", result["warning"])

    def test_credit_only_what_was_sent(self):
        self.add_invoice()
        with self.assertRaises(ToolError):
            self.preview(
                "create_draft_credit_invoice", invoice="5", credited_lines=["12"]
            )
        self.add_invoice(state="draft")
        with self.assertRaises(ToolError):
            self.preview(
                "create_draft_credit_invoice", invoice="5", credited_lines=["11"]
            )

    def test_change_draft(self):
        self.add_invoice(state="draft", invoice_id=None, reference="V1")
        arguments = {
            "invoice": "5",
            "reference": "V2",
            "lines": [{"id": "11", "price": 50}, NOTICE, {"id": "11", "delete": True}],
        }
        _subject, rows = self.preview("update_draft_invoice", **arguments)
        self.assertEqual(rows[0], ("V1", "V2"))
        self.assertEqual(
            rows[1],
            (
                "1 x × € 100.00 · Borg · Borgen · Geen btw",
                "1 x × € 50.00 · Borg · Borgen · Geen btw",
            ),
        )
        self.administration.patch.return_value = {"id": "5"}
        self.call("update_draft_invoice", **arguments)
        data = self.administration.patch.call_args.kwargs["data"]["sales_invoice"]
        self.assertEqual(
            data["details_attributes"],
            [
                {"id": "11", "price": "50"},
                {
                    "description": "Opzegtermijn",
                    "price": "20",
                    "ledger_account_id": "2",
                    "tax_rate_id": "21",
                },
                {"id": "11", "_destroy": True},
            ],
        )

    def test_sent_invoices_stay_the_same(self):
        self.add_invoice()
        with self.assertRaisesMessage(ToolError, "draft"):
            self.call("update_draft_invoice", invoice="5", reference="V2")
        self.administration.patch.assert_not_called()

    def test_send_manually(self):
        self.add_invoice(
            state="draft",
            invoice_id=None,
            total_price_incl_tax="100.0",
            contact_id="77",
            contact={"company_name": "Orkest", "email": "orkest@example.com"},
        )
        arguments = {"invoice": "5", "method": "manual", "total": 100}
        preview = make_preview("send_invoice", arguments, self.user)
        self.assertFalse(preview["is_email"])
        self.assertIn("geen e-mail", preview["notice"])
        self.assertNotIn("orkest@example.com", str(preview))
        self.assertEqual(preview["rows"][-1]["new"], "€ 100.00")
        self.assertIsNone(self.call("send_invoice", **arguments)["is_emailed_to"])
        self.administration.patch.assert_called_once_with(
            "sales_invoices/5/send_invoice",
            data={"sales_invoice_sending": {"delivery_method": "Manual"}},
        )

    def test_send_by_email(self):
        contact = {"company_name": "Orkest", "email": "orkest@example.com"}
        self.add_invoice(
            state="draft",
            total_price_incl_tax="100.0",
            contact=contact | {"send_invoices_to_email": "geld@example.com"},
        )
        arguments = {"invoice": "5", "method": "email", "total": 100, "message": "Hoi"}
        preview = make_preview("send_invoice", arguments, self.user)
        self.assertTrue(preview["is_email"])
        self.assertEqual(preview["rows"][0]["new"], "geld@example.com")
        self.assertEqual(preview["rows"][1]["new"], "Hoi")
        self.call("send_invoice", **arguments)
        self.assertEqual(
            self.administration.patch.call_args.kwargs["data"],
            {
                "sales_invoice_sending": {
                    "delivery_method": "Email",
                    "email_address": "geld@example.com",
                    "email_message": "Hoi",
                }
            },
        )

    def test_send_only_what_was_seen(self):
        arguments = {"invoice": "5", "method": "email", "total": 100}
        for values, error in (
            ({"state": "open"}, "Only a draft"),
            ({"state": "draft", "total_price_incl_tax": "120.0"}, "total"),
            ({"state": "draft"}, "no email address"),
        ):
            self.add_invoice(**{"total_price_incl_tax": "100.0"} | values)
            with (
                self.subTest(error=error),
                self.assertRaisesMessage(ToolError, error),
            ):
                self.call("send_invoice", **arguments)
        self.administration.patch.assert_not_called()

    def test_notes(self):
        notes = [
            {"note": "Betaalt later", "user_id": "9", "todo": False},
            {"note": None, "todo_type": "sales_invoice_due"},
        ]
        self.responses["users"] = [{"id": "9", "name": "Robert"}]
        self.add_invoice(notes=notes)
        (note,) = self.call("get_invoice", invoice="5")["notes"]
        self.assertEqual((note["text"], note["by"]), ("Betaalt later", "Robert"))

        self.responses["contacts/77"] = {"id": "77"}
        arguments = {"contact": self.contact.pk, "text": "Gebeld"}
        _subject, rows = self.preview("add_moneybird_note", **arguments)
        self.assertEqual(rows, [(None, "Gebeld")])
        self.call("add_moneybird_note", **arguments)
        self.administration.post.assert_called_once_with(
            "contacts/77/notes", data={"note": {"note": "Gebeld"}}
        )
        self.administration.post.reset_mock()
        self.responses["estimates/3"] = {"id": "3", "estimate_id": "OFF-1"}
        self.responses["documents/receipts/4"] = {"id": "4", "reference": "B1"}
        for kind, document, name in (
            ("sales_invoice", "5", "2026-5"),
            ("contract", "3", "OFF-1"),
            ("receipt", "4", "B1"),
        ):
            with self.subTest(kind=kind):
                subject, _rows = self.preview(
                    "add_moneybird_note", kind=kind, document=document, text="Gebeld"
                )
                self.assertIn(name, subject)
        for wrong in ({}, {"kind": "receipt"}, {"contact": 1, "document": "5"}):
            with self.subTest(wrong=wrong), self.assertRaises(ToolError):
                self.preview("add_moneybird_note", text="Gebeld", **wrong)

    def test_customer(self):
        self.responses["contacts/77"] = {"id": "77", "notes": []}
        self.responses["sales_invoices"] = [
            {"id": "5", "state": "late", "details": [DEPOSIT]}
        ]
        asset = self.create_asset("V9")
        Remark.objects.create(asset=asset, remark="Terug van Schumann")
        Invoice.objects.create(
            moneybird_id=5, version=1, contact_moneybird_id=77, deposit=100, unpaid=0
        )
        Ticket.objects.create(description="Snaar", contact=self.contact)
        result = self.call("get_customer", contact=self.contact.pk)
        self.assertEqual(result["invoices"]["invoices"][0]["state"], "late")
        self.assertEqual(result["invoices"]["invoices"][0]["lines"], ["Borg · 100.0"])
        names = [a["number"] for a in result["assets_with_this_name"]["assets"]]
        self.assertEqual(names, ["V9"])
        self.assertEqual(result["tickets"][0]["description"], "Snaar")
        self.assertEqual(float(result["deposit_on_invoices"]), 100)
        self.assertEqual(result["invoices_with_deposit"][0]["id"], "5")
        self.assertIn("error", result["contracts"])

    def test_contract(self):
        contract = {
            "id": "3",
            "estimate_id": "OFF-1",
            "state": "accepted",
            "sent_at": "2026-12-01",
            "pre_text": "Huurovereenkomst",
            "details": [{"description": "V1", "price": "20.0"}],
        }
        self.responses |= {"estimates": [contract], "estimates/3": contract}
        found = self.call("search_contracts", contact=self.contact.pk)["contracts"]
        self.assertEqual(found[0]["sent_at"], "2026-12-01")
        self.assertEqual(found[0]["lines"], ["V1"])
        result = self.call("get_contract", contract="3")
        self.assertEqual(result["text_before_lines"], "Huurovereenkomst")

    def test_invoice_by_number(self):
        self.responses["sales_invoices/find_by_invoice_id/2026-5"] = {"id": "5"}
        found = self.call("search_invoices", invoice_number="2026-5")["invoices"]
        self.assertEqual(found[0]["id"], "5")

    def test_create_draft(self):
        arguments = {"contact": self.contact.pk, "lines": [NOTICE], "reference": "V1"}
        subject, rows = self.preview("create_draft_invoice", **arguments)
        self.assertIn("clara@example.com", subject)
        self.assertEqual(len(rows), 2)
        self.administration.post.return_value = {"id": "5", "state": "draft"}
        self.call("create_draft_invoice", **arguments)
        data = self.administration.post.call_args.kwargs["data"]["sales_invoice"]
        self.assertEqual(data["contact_id"], "77")
        self.assertTrue(data["prices_are_incl_tax"])

    def test_change_document(self):
        self.responses["documents/receipts/5"] = {
            "id": "5",
            "date": "2026-03-01",
            "details": [DEPOSIT],
        }
        arguments = {
            "kind": "receipt",
            "document": "5",
            "date": "2026-03-02",
            "contact": self.contact.pk,
            "lines": [{"id": "11", "ledger_account": "Reparaties"}],
        }
        _subject, rows = self.preview("update_document", **arguments)
        self.assertEqual(rows[0], ("–", str(self.contact)))
        self.assertIn("Reparaties", rows[2][1])
        self.administration.patch.return_value = {"id": "5"}
        self.call("update_document", **arguments)
        self.assertEqual(
            self.administration.patch.call_args.kwargs["data"],
            {
                "receipt": {
                    "contact_id": "77",
                    "date": "2026-03-02",
                    "details_attributes": [{"id": "11", "ledger_account_id": "2"}],
                }
            },
        )

    def add_product(self):
        product = {
            "id": "3",
            "title": "Tarief 10",
            "price": "10.0",
            "frequency": 1,
            "frequency_type": "month",
            "ledger_account_id": "2",
            "tax_rate_id": "21",
            "workflow_id": "9",
        }
        self.responses |= {"products": [product], "products/3": product}

    def test_create_product(self):
        self.add_product()
        product = self.call("search_products")[0]
        self.assertEqual(
            (product["ledger_account"], product["tax_rate"]), ("Reparaties", "21% btw")
        )
        arguments = {"title": "Tarief 12", "price": 12, "like": "3"}
        _subject, rows = self.preview("create_product", **arguments)
        self.assertEqual(
            [new for _old, new in rows],
            ["Tarief 12", "–", "€ 12.00", "1 × maand", "Reparaties", "21% btw"],
        )
        self.administration.post.return_value = {"id": "4"}
        self.call("create_product", **arguments)
        self.administration.post.assert_called_once_with(
            "products",
            data={
                "product": {
                    "title": "Tarief 12",
                    "price": "12",
                    "frequency": 1,
                    "frequency_type": "month",
                    "ledger_account_id": "2",
                    "tax_rate_id": "21",
                    "workflow_id": "9",
                }
            },
        )
        for wrong in ({"title": "tarief 10"}, {"like": None}):
            values = {k: v for k, v in (arguments | wrong).items() if v is not None}
            with self.subTest(wrong), self.assertRaises(ToolError):
                self.preview("create_product", **values)

    def test_change_product(self):
        self.add_product()
        arguments = {"product": "3", "title": "Tarief 10", "price": 11}
        subject, rows = self.preview("update_product", **arguments)
        self.assertEqual((subject, rows), ("Tarief 10", [("€ 10.00", "€ 11.00")]))
        self.administration.patch.return_value = {"id": "3"}
        self.call("update_product", **arguments)
        self.administration.patch.assert_called_once_with(
            "products/3", data={"product": {"title": "Tarief 10", "price": "11"}}
        )
        with self.assertRaises(ToolError):
            self.preview("update_product", product="3")

    def test_start_subscription(self):
        self.responses["products/3"] = {
            "id": "3",
            "title": "Viool",
            "price": "14.5",
            "frequency_type": "month",
        }
        arguments = {
            "contact": self.contact.pk,
            "product": "3",
            "start_date": "2026-04-01",
            "reference": "V1, B2",
        }
        _subject, rows = self.preview("start_subscription", **arguments)
        self.assertEqual(rows[0], (None, "Viool · € 14.50"))
        self.administration.post.return_value = {
            "id": "8",
            "contact_id": "77",
            "reference": "V1, B2",
            "start_date": "2026-04-01",
        }
        result = self.call("start_subscription", **arguments)
        self.assertEqual(Subscription.objects.get().pk, result["id"])
        self.responses["products/3"]["frequency_type"] = None
        with self.assertRaises(ToolError):
            self.call("start_subscription", **arguments)

    def test_stop_subscription(self):
        subscription = Subscription.objects.create(
            reference="V1",
            contact=self.contact,
            moneybird_id=8,
            start_date=date(2026, 1, 1),
        )
        arguments = {"subscription": subscription.pk, "end_date": "2026-04-30"}
        _subject, rows = self.preview("stop_subscription", **arguments)
        self.assertEqual(rows, [("–", "30 april 2026")])
        self.administration.delete.return_value = {
            "id": "8",
            "contact_id": "77",
            "reference": "V1",
            "end_date": "2026-04-01",
        }
        result = self.call("stop_subscription", **arguments)
        self.administration.delete.assert_called_once_with(
            "subscriptions/8", data={"subscription": {"end_date": "2026-04-30"}}
        )
        self.assertIn("warning", result)
        with self.assertRaisesMessage(ToolError, "already ends"):
            self.call("stop_subscription", **arguments)

    def add_subscription(self, **product):
        self.add_product()
        self.responses["products/4"] = {
            "id": "4",
            "title": "Tarief 12",
            "price": "12.0",
            "frequency_type": "month",
            "ledger_account_id": "2",
            "tax_rate_id": "21",
        }
        self.responses["subscriptions/8"] = {
            "id": "8",
            "contact_id": "77",
            "reference": "V1",
            "subscription_products": [
                {
                    "product_id": "3",
                    "product": self.responses["products/3"],
                    "amount": "1 x",
                    "discount": "5.0",
                }
                | product
            ],
        }
        self.responses["subscriptions/8/additional_charges"] = [
            {"description": "Snaar", "amount": "1 x", "price": "8.0"}
        ]
        return Subscription.objects.create(
            reference="V1", contact=self.contact, moneybird_id=8
        ).pk

    def test_change_rate(self):
        pk = self.add_subscription()
        found = self.call("get_subscription", subscription=pk)
        self.assertEqual(found["products"][0]["title"], "Tarief 10")
        self.assertEqual(found["extra_charges"][0]["description"], "Snaar")
        arguments = {"subscription": pk, "product": "4"}
        _subject, rows = self.preview("change_subscription_product", **arguments)
        self.assertEqual(rows[0], ("Tarief 10 · € 10.00", "Tarief 12 · € 12.00"))
        self.administration.patch.return_value = self.responses["subscriptions/8"]
        self.call("change_subscription_product", **arguments)
        self.administration.patch.assert_called_once_with(
            "subscriptions/8",
            data={
                "subscription": {"product_id": "4", "amount": "1 x", "discount": "5.0"}
            },
        )
        with self.assertRaisesMessage(ToolError, "already has"):
            self.call("change_subscription_product", subscription=pk, product="3")

    def test_change_only_running_subscriptions(self):
        pk = self.add_subscription(end_date="2020-01-01")
        for name, extra in (
            ("change_subscription_product", {}),
            ("add_subscription_charge", {"description": "Snaar"}),
        ):
            with self.subTest(name), self.assertRaises(ToolError):
                self.preview(name, subscription=pk, product="4", **extra)

    def test_extra_charge(self):
        pk = self.add_subscription()
        arguments = {"subscription": pk, "product": "4", "description": "Snaar"}
        _subject, rows = self.preview("add_subscription_charge", **arguments)
        self.assertEqual(
            [new for _old, new in rows], ["Snaar", "€ 12.00", "Reparaties", "21% btw"]
        )
        self.administration.post.return_value = {"id": "1"}
        self.call("add_subscription_charge", price=7.5, **arguments)
        self.administration.post.assert_called_once_with(
            "subscriptions/8/additional_charges",
            data={
                "product_id": "4",
                "amount": "1",
                "period": "this_month",
                "description": "Snaar",
                "price": "7.5",
            },
        )

    def test_settle_credit_invoice(self):
        self.add_invoice(state="open", total_unpaid="100.0")
        credit = {
            "id": "6",
            "invoice_id": "2026-6",
            "state": "open",
            "original_sales_invoice_id": "5",
            "total_price_incl_tax": "-40.0",
            "total_unpaid": "-40.0",
        }
        self.responses["sales_invoices/6"] = credit
        _subject, rows = self.preview("settle_credit_invoice", invoice="6")
        self.assertEqual(rows, [(None, "2026-5 · Orkest"), (None, "€ 40.00")])
        self.call("settle_credit_invoice", invoice="6")
        self.administration.patch.assert_called_once_with(
            "sales_invoices/6/register_payment_creditinvoice", data={}
        )
        self.administration.reset_mock()
        with self.assertRaises(ToolError):
            self.preview("settle_credit_invoice", invoice="5")
        self.add_invoice(state="paid", total_unpaid="0.0")
        with self.assertRaisesMessage(ToolError, "money back"):
            self.preview("settle_credit_invoice", invoice="6")
        self.responses["sales_invoices/6"] = credit | {"total_unpaid": "0.0"}
        with self.assertRaisesMessage(ToolError, "already"):
            self.preview("settle_credit_invoice", invoice="6")

    def test_book_without_the_bank(self):
        arguments = {
            "invoice": "5",
            "ledger_account": "Borgen",
            "date": "2026-03-01",
        }
        self.add_invoice(state="open", total_unpaid="100.0")
        _subject, rows = self.preview("book_invoice_payment", **arguments)
        self.assertEqual(
            rows, [(None, "€ 100.00"), (None, "Borgen"), (None, "1 maart 2026")]
        )
        self.call("book_invoice_payment", **arguments)
        self.administration.post.assert_called_once_with(
            "sales_invoices/5/payments",
            data={
                "payment": {
                    "payment_date": "2026-03-01",
                    "price": "100.0",
                    "manual_payment_action": "balance_settlement",
                    "ledger_account_id": "1",
                }
            },
        )
        for values in (
            {"state": "paid", "total_unpaid": "0.0"},
            {"state": "open", "total_unpaid": "-40.0"},
        ):
            self.add_invoice(**values)
            with self.subTest(values=values), self.assertRaises(ToolError):
                self.preview("book_invoice_payment", **arguments)

    def test_unlink_transaction(self):
        self.add_invoice()
        self.responses["financial_mutations/9"] = {
            "id": "9",
            "amount": "100.0",
            "payments": [
                {
                    "id": "20",
                    "invoice_type": "SalesInvoice",
                    "invoice_id": "5",
                    "price": "60.0",
                }
            ],
            "ledger_account_bookings": [
                {"id": "21", "ledger_account_id": "1", "price": "40.0"}
            ],
        }
        for booking, kind, name in (
            ("20", "Payment", "2026-5 · Orkest"),
            ("21", "LedgerAccountBooking", "Borgen"),
        ):
            with self.subTest(kind=kind):
                self.administration.reset_mock(side_effect=False)
                arguments = {"transaction": "9", "booking": booking}
                _subject, rows = self.preview("unlink_transaction", **arguments)
                self.assertEqual(rows[1], (name, "–"))
                self.call("unlink_transaction", **arguments)
                self.administration.delete.assert_called_once_with(
                    "financial_mutations/9/unlink_booking",
                    data={"booking_type": kind, "booking_id": booking},
                )
        with self.assertRaises(ToolError):
            self.call("unlink_transaction", transaction="9", booking="22")

    def test_portal_link(self):
        self.responses["customer_contact_portal/77"] = "https://example.com/portal"
        self.preview("make_portal_link", contact=self.contact.pk)
        result = self.call("make_portal_link", contact=self.contact.pk)
        self.assertEqual(result, {"url": "https://example.com/portal"})

    def test_create_document(self):
        self.responses["documents/purchase_invoices"] = [{"id": "1", "reference": "F1"}]
        arguments = {
            "kind": "purchase_invoice",
            "contact": self.contact.pk,
            "date": "2026-02-01",
            "reference": "F2",
            "lines": [NOTICE],
        }
        _subject, rows = self.preview("create_document", **arguments)
        self.assertEqual(rows[:2], [(None, "1 februari 2026"), (None, "F2")])
        self.administration.post.return_value = {"id": "2"}
        self.call("create_document", **arguments)
        call = self.administration.post.call_args
        self.assertEqual(call.args, ("documents/purchase_invoices",))
        data = call.kwargs["data"]["purchase_invoice"]
        self.assertEqual((data["contact_id"], data["date"]), ("77", "2026-02-01"))
        self.assertEqual(data["details_attributes"][0]["tax_rate_id"], "21")
        with self.assertRaisesMessage(ToolError, "already exists"):
            self.call("create_document", **arguments | {"reference": "f1"})

    def test_view_attachments(self):
        pdf, photo = BytesIO(), BytesIO()
        pages = [Image.new("RGB", (50, 70)) for _ in range(6)]
        pages[0].save(pdf, "PDF", save_all=True, append_images=pages[1:])
        pages[0].save(photo, "JPEG")
        files = {"1": photo.getvalue(), "2": pdf.getvalue(), "3": b"broken"}
        self.administration.download.side_effect = lambda path: files[
            path.split("/")[-2]
        ]
        document = {"attachments": [{"id": "3"}, {"id": "1"}, {"id": "2"}]}
        self.responses["documents/receipts/5"] = document
        text, *images = call_tool(
            "view_attachments", {"kind": "receipt", "document": "5"}, self.user
        )
        self.assertEqual(
            [(f["pages"], f["shown_pages"]) for f in json.loads(text["text"])["files"]],
            [(None, 0), (1, 1), (6, 3)],
        )
        self.assertEqual(len(images), 4)

    def test_add_attachment(self):
        self.add_invoice()
        asset = self.create_asset("V1")
        photo = BytesIO()
        Image.new("RGB", (5, 5)).save(photo, "JPEG")
        Attachment.objects.create(
            asset=asset, attachment=ContentFile(photo.getvalue(), "bon.jpg")
        )
        arguments = {"kind": "sales_invoice", "document": "5", "asset": "V1"}
        _subject, rows = self.preview("add_attachment", photo=1, **arguments)
        self.assertEqual(rows, [(None, "V1 · 1")])
        self.call("add_attachment", photo=1, **arguments)
        path, (_name, content) = self.administration.upload.call_args.args
        self.assertEqual(path, "sales_invoices/5/attachments")
        self.assertEqual(content, photo.getvalue())
        with self.assertRaises(ToolError):
            self.preview("add_attachment", photo=2, **arguments)

    def test_delete_draft(self):
        self.add_invoice(state="draft")
        _subject, rows = self.preview("delete_draft_invoice", invoice="5")
        self.assertEqual(rows, [(None, "1 x × € 100.00 · Borg · Borgen")])
        self.call("delete_draft_invoice", invoice="5")
        self.administration.delete.assert_called_once_with("sales_invoices/5", data={})
        self.add_invoice()
        with self.assertRaises(ToolError):
            self.call("delete_draft_invoice", invoice="5")

    def test_unpaid_invoices(self):
        self.add_invoice(state="late", total_unpaid="100.0")
        _subject, rows = self.preview("pause_reminders", invoice="5", is_paused=True)
        self.assertEqual(rows[1], ("automatisch", "gepauzeerd"))
        self.call("pause_reminders", invoice="5", is_paused=True)
        self.administration.post.assert_called_once_with(
            "sales_invoices/5/pause", data={}
        )
        with self.assertRaises(ToolError):
            self.call("pause_reminders", invoice="5", is_paused=False)
        arguments = {"invoice": "5", "date": "2026-03-01"}
        self.administration.reset_mock(side_effect=False)
        _subject, rows = self.preview("mark_as_uncollectible", **arguments)
        self.assertEqual(rows, [(None, "€ 100.00"), (None, "1 maart 2026")])
        self.call("mark_as_uncollectible", **arguments)
        self.administration.patch.assert_called_once_with(
            "sales_invoices/5/mark_as_uncollectible",
            data={"uncollectible_date": "2026-03-01"},
        )
        self.add_invoice(state="paid")
        with self.assertRaises(ToolError):
            self.call("mark_as_uncollectible", **arguments)

    def test_double_contacts(self):
        double = Contact.objects.create(
            first_name="clara", last_name="schumann", moneybird_id=78
        )
        Contact.objects.create(
            company_name="Oud", email="CLARA@example.com", moneybird_id=79
        )
        self.administration.post.return_value = [
            {"id": "78", "archived": False},
            {"id": "79", "archived": True},
        ]
        found = self.call("find_double_contacts")
        self.assertEqual(found["count"], 1)
        self.assertEqual(
            [contact["id"] for contact in found["groups"][0]["contacts"]],
            [self.contact.pk, double.pk],
        )
        self.assertEqual(found["groups"][0]["same"], ["name"])

    def test_archive_contact(self):
        self.responses |= {"contacts/77": {"archived": False}, "sales_invoices": []}
        _subject, rows = self.preview("archive_contact", contact=self.contact.pk)
        self.assertEqual(rows, [(None, "nee")])
        self.call("archive_contact", contact=self.contact.pk)
        self.administration.patch.assert_called_once_with(
            "contacts/77/archive", data={}
        )
        self.responses["sales_invoices"] = [{"id": "5"}]
        with self.assertRaisesMessage(ToolError, "unpaid"):
            self.call("archive_contact", contact=self.contact.pk)
        Subscription.objects.create(
            reference="V1", contact=self.contact, moneybird_id=8
        )
        with self.assertRaisesMessage(ToolError, "subscription"):
            self.call("archive_contact", contact=self.contact.pk)

    def test_history(self):
        self.responses["events"] = [
            {"user_id": "1", "action": "contact_updated", "data": {"city": ["A", "B"]}}
        ]
        found = self.call("get_history", contact=self.contact.pk)
        self.assertEqual(
            (found[0]["by"], found[0]["action"]), ("unknown", "contact_updated")
        )
        self.responses["users"] = [{"id": "1", "name": "Robert"}]
        self.assertEqual(self.call("get_history", kind="Contact")[0]["by"], "Robert")
        with self.assertRaises(ToolError):
            self.call("get_history")

    def test_contacts(self):
        with self.assertRaisesMessage(ToolError, "already has this email"):
            self.preview("create_contact", first_name="C", email="Clara@example.com")
        with self.assertRaises(ToolError):
            self.preview("create_contact", city="Nijmegen")
        for wrong in ({"email": "clara"}, {"country": "Nederland"}, {}):
            with self.subTest(wrong=wrong), self.assertRaises(ToolError):
                self.preview("update_contact", contact=self.contact.pk, **wrong)
        _subject, rows = self.preview(
            "update_contact", contact=self.contact.pk, city="Nijmegen"
        )
        self.assertEqual(rows, [("–", "Nijmegen")])
        with mock.patch.object(Contact, "push_to_moneybird") as push:
            result = self.call(
                "update_contact", contact=self.contact.pk, city="Nijmegen"
            )
        push.assert_called_once_with(("city",))
        self.assertEqual(result["city"], "Nijmegen")

    def test_mandates(self):
        self.administration.post.return_value = {"url": "https://example.com/mandate"}
        result = self.call("make_mandate_link", contact=self.contact.pk)
        self.assertEqual(result["url"], "https://example.com/mandate")
        self.call("email_mandate_request", contact=self.contact.pk, message="Hallo")
        self.administration.post.assert_called_with(
            "contacts/77/moneybird_payments_mandate",
            data={"mandate_request": {"email_message": "Hallo"}},
        )
        Contact.objects.update(moneybird_payments_mandate=True)
        with self.assertRaisesMessage(ToolError, "already has a mandate"):
            self.call("make_mandate_link", contact=self.contact.pk)

    def test_link_transaction(self):
        self.responses["financial_mutations/9"] = {
            "id": "9",
            "amount": "-100.0",
            "amount_open": "-100.0",
            "state": "unprocessed",
            "message": "Borg terug",
        }
        self.responses["documents/receipts/5"] = {
            "id": "5",
            "reference": "R5",
            "total_price_incl_tax": "90.0",
            "payments": [{"price": "10.0"}],
        }
        for target, kind, pk, amount in (
            ({"ledger_account": "Borgen"}, "LedgerAccount", "1", "100.0"),
            ({"document": "5"}, "Document", "5", "80.0"),
        ):
            with self.subTest(kind=kind):
                self.administration.reset_mock(side_effect=False)
                _subject, rows = self.preview(
                    "link_transaction", transaction="9", **target
                )
                self.assertEqual(rows[2], (None, f"€ {float(amount):.2f}"))
                self.call("link_transaction", transaction="9", **target)
                self.administration.patch.assert_called_once_with(
                    "financial_mutations/9/link_booking",
                    data={
                        "booking_type": kind,
                        "booking_id": pk,
                        "price_base": amount,
                    },
                )
        self.responses["financial_mutations/9"]["state"] = "processed"
        with self.assertRaises(ToolError):
            self.preview("link_transaction", transaction="9", ledger_account="Borgen")
        with self.assertRaises(ToolError):
            self.preview("link_transaction", transaction="9")

    def test_unclear_errors(self):
        self.administration.post.side_effect = Administration.ConnectionError("x")
        with self.assertRaisesMessage(ToolError, "Check there"):
            self.call("make_mandate_link", contact=self.contact.pk)

    def test_permission(self):
        colleague = get_user_model().objects.create_user("colleague")
        for codename in ("use_assistant", "view_bookkeeping"):
            colleague.user_permissions.add(Permission.objects.get(codename=codename))
        arguments = {"contact": self.contact.pk}
        for function in (make_preview, call_tool):
            with self.assertRaisesMessage(ToolError, "permission"):
                function("make_mandate_link", arguments, colleague)
