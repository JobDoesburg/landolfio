import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from accounting.models import Contact
from inventory_frontend.tests.base import FrontendTestCase
from mcp_server.tools.invoices import find_all_by_name
from mcp_server.tools import ToolError, call_tool
from moneybird.administration import Administration

LEDGER_ACCOUNTS = [
    {"id": "1", "name": "Borgen"},
    {"id": "2", "name": "Reparaties"},
    {"id": "3", "name": "Reparaties stokken"},
    {"id": "4", "name": "Oude borgen"},
]


class BookkeepingTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.responses = {"ledger_accounts": LEDGER_ACCOUNTS}
        administration = mock.Mock(spec=Administration)
        administration.get.side_effect = self.respond
        patch = mock.patch(
            "mcp_server.tools.invoices.get_moneybird_administration",
            return_value=administration,
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.requests = []
        self.contact = Contact.objects.create(
            first_name="Clara", last_name="Schumann", moneybird_id=77
        )

    def respond(self, path, params=None):
        self.requests.append((path, params))
        response = self.responses[path]
        return response(params) if callable(response) else response

    def call(self, name, **arguments):
        return json.loads(call_tool(name, arguments, self.user)[0]["text"])

    def test_search_documents(self):
        self.responses["documents/receipts"] = [
            {"id": "5", "state": "open", "details": [{"description": "Kam"}]}
        ]
        result = self.call(
            "search_documents",
            kind="receipt",
            contact=self.contact.pk,
            states=["open", "late"],
            ledger_account="reparaties",
        )
        self.assertEqual(result["documents"][0]["lines"], ["Kam"])
        self.assertEqual(
            self.requests[-1][1]["filter"],
            "contact_id:77,state:open|late,ledger_account_id:2",
        )

    def test_unclear_ledger_account(self):
        for name in ("borg", "viool"):
            with self.subTest(name=name), self.assertRaises(ToolError):
                self.call("search_documents", kind="receipt", ledger_account=name)

    def test_no_other_filters(self):
        with self.assertRaises(ToolError):
            self.call("search_documents", kind="receipt", period="x,state:all")
        with self.assertRaises(ToolError):
            self.call("get_document", kind="receipt", document="../contacts")

    def test_get_document(self):
        self.responses["documents/purchase_invoices/5"] = {
            "id": "5",
            "contact": {"company_name": "Bouwer"},
            "details": [{"description": "Kam", "ledger_account_id": "2"}],
            "payments": [{"price": "10.0", "financial_mutation_id": "9"}],
        }
        result = self.call("get_document", kind="purchase_invoice", document="5")
        self.assertEqual(result["supplier"], "Bouwer")
        self.assertEqual(result["lines"][0]["ledger_account"], "Reparaties")
        self.assertEqual(result["payments"][0]["transaction"], "9")

    def refuse_long_periods(self, params):
        first, last = params["filter"].split("period:")[1].split("..")
        if int(last) - int(first) > 2:
            raise Administration.InvalidData(400, "Too many")
        return [
            {
                "id": first,
                "date": f"{first[:4]}-{first[4:6]}-{first[6:]}",
                "amount": "-50.0",
                "contra_account_name": "C. Schumann" if first[-1] != "1" else "Bouwer",
                "message": "Borg V1",
                "ledger_account_bookings": [{"ledger_account_id": "1"}],
            }
        ]

    def test_split_a_long_period(self):
        self.responses["financial_mutations"] = self.refuse_long_periods
        result = self.call(
            "search_transactions",
            first_date="2026-03-01",
            last_date="2026-03-08",
            query="borg schumann",
            direction="paid",
            amount=50,
        )
        self.assertEqual(
            [item["date"] for item in result["transactions"]],
            ["2026-03-07", "2026-03-05", "2026-03-03"],
        )
        self.assertEqual(result["total"], "-150.0")
        self.assertEqual(
            result["transactions"][0]["linked_to"][0]["ledger_account"], "Borgen"
        )
        self.assertTrue(
            self.requests[0][1]["filter"].startswith(
                "amount_from:50,amount_to:50,mutation_type:debit,period:"
            )
        )

    def test_too_many_transactions(self):
        self.responses["financial_mutations"] = self.refuse_long_periods
        with self.assertRaisesMessage(ToolError, "too many"):
            self.call(
                "search_transactions", first_date="2020-01-01", last_date="2026-01-01"
            )
        self.assertEqual(len(self.requests), 16)

    def test_wrong_dates(self):
        for first, last in (("2026-02-31", "2026-03-01"), ("2026-03-02", "2026-03-01")):
            with self.subTest(first=first), self.assertRaises(ToolError):
                self.call("search_transactions", first_date=first, last_date=last)

    def test_report(self):
        self.responses["reports/balance_sheet"] = {
            "credit": {
                "provisions": [],
                "current_liabilities": [
                    {"ledger_account_id": "1", "value": "500.0", "children": []}
                ],
            }
        }
        result = self.call("get_report", report="balance_sheet", period="202612")
        self.assertEqual(
            result,
            {"credit": {"current_liabilities": [{"name": "Borgen", "value": "500.0"}]}},
        )

    def test_bookings(self):
        self.responses["reports/journal_entries"] = [
            {"amount": "75.0", "ledger_account_id": "1", "contact_id": "77"}
        ]
        result = self.call(
            "search_bookings",
            period="this_year",
            contact=self.contact.pk,
            ledger_account="Borgen",
        )
        self.assertEqual(result["bookings"][0]["contact"], str(self.contact))
        self.assertEqual(self.requests[-1][1]["ledger_account_id"], "1")
        with self.assertRaises(ToolError):
            self.call("search_bookings", period="this_year")

    def test_bookings_of_several_years(self):
        self.responses["reports/journal_entries"] = lambda params: [
            {"amount": "1.0", "description": params["period"]}
        ]
        result = self.call(
            "search_bookings", period="202411..202602", contact=self.contact.pk
        )
        self.assertEqual(
            [booking["description"] for booking in result["bookings"]],
            ["202411..202412", "202501..202512", "202601..202602"],
        )
        for period in ("202602..202411", "190001..202612"):
            with self.subTest(period=period), self.assertRaises(ToolError):
                self.call("search_bookings", period=period, contact=self.contact.pk)

    def test_part_of_the_name_gives_all_ledger_accounts(self):
        names = [account["name"] for account in LEDGER_ACCOUNTS]
        accounts = dict(enumerate(names))
        self.assertEqual(find_all_by_name(names[0], accounts, "ledger account"), [0])
        accounts = {1: "Schade (21%)", 2: "Premie schade", 3: "Huur"}
        found = find_all_by_name("schade", accounts, "ledger account")
        self.assertEqual(found, [1, 2])

    def test_permissions(self):
        self.responses["reports/profit_loss"] = {}
        colleague = get_user_model().objects.create_user("colleague")
        colleague.user_permissions.add(Permission.objects.get(codename="use_assistant"))
        arguments = {"report": "profit_and_loss", "period": "this_year"}
        with self.assertRaisesMessage(ToolError, "permission"):
            call_tool("get_report", arguments, colleague)
        self.assertEqual(self.requests, [])

    def test_no_access_on_moneybird(self):
        def refuse(_params):
            raise Administration.Unauthorized(403)

        self.responses["reports/profit_loss"] = refuse
        with self.assertRaisesMessage(ToolError, "no access"):
            self.call("get_report", report="profit_and_loss", period="this_year")
