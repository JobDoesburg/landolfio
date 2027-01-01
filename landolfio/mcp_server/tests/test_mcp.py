import json
from datetime import date, timedelta
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from oauth2_provider.models import AccessToken

from accounting.models.contact import Contact
from inventory.models.asset import Asset
from inventory.models.asset_property import AssetProperty
from inventory.models.collection import Collection
from inventory_frontend.tests.base import FrontendTestCase
from mcp_server.tools import TOOLS

VERSION = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": VERSION,
    "io.modelcontextprotocol/clientCapabilities": {},
}


class McpTestCase(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.client.logout()
        self.token = AccessToken.objects.create(
            user=self.user,
            token="token",
            scope="landolfio",
            expires=timezone.now() + timedelta(hours=1),
        )

    def send(self, message, **headers):
        return self.client.post(
            "/mcp",
            message,
            content_type="application/json",
            headers={"Authorization": "Bearer token", **headers},
        )

    def request(self, method, params=None, **headers):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        return self.send(message, **headers)

    def call(self, name, /, **arguments):
        response = self.request("tools/call", {"name": name, "arguments": arguments})
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["result"]
        text = result["content"][0]["text"]
        self.assertFalse(result["isError"], text)
        return json.loads(text)

    def call_with_error(self, name, /, **arguments):
        response = self.request("tools/call", {"name": name, "arguments": arguments})
        result = response.json()["result"]
        self.assertTrue(result["isError"], result)
        return result["content"][0]["text"]


class ProtocolTest(McpTestCase):
    def test_only_with_a_token(self):
        response = self.client.post("/mcp", {}, content_type="application/json")
        self.assertEqual(response.status_code, 401)
        self.client.force_login(self.user)
        response = self.client.post("/mcp", {}, content_type="application/json")
        self.assertEqual(response.status_code, 401)
        self.token.scope = ""
        self.token.save()
        self.assertEqual(self.request("ping").status_code, 403)

    def test_only_post(self):
        response = self.client.get("/mcp", headers={"Authorization": "Bearer token"})
        self.assertEqual(response.status_code, 405)

    def test_older_client(self):
        response = self.request("initialize", {"protocolVersion": "2025-06-18"})
        result = response.json()["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("instructions", result)
        response = self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((response.status_code, response.content), (202, b""))
        self.assertEqual(self.request("ping").json()["result"], {})
        response = self.request("tools/list", **{"MCP-Protocol-Version": "2025-06-18"})
        self.assertEqual(len(response.json()["result"]["tools"]), len(TOOLS))
        self.assertEqual(self.request("nothing").json()["error"]["code"], -32601)

    def test_modern_client(self):
        headers = {"MCP-Protocol-Version": VERSION, "Mcp-Method": "server/discover"}
        response = self.request("server/discover", {"_meta": META}, **headers)
        result = response.json()["result"]
        self.assertIn(VERSION, result["supportedVersions"])
        self.assertEqual(result["resultType"], "complete")
        headers["Mcp-Method"] = "nothing"
        response = self.request("nothing", {"_meta": META}, **headers)
        self.assertEqual(response.status_code, 404)

    def test_headers_have_to_match(self):
        params = {"_meta": META, "name": "get_options"}
        headers = {"MCP-Protocol-Version": VERSION, "Mcp-Method": "tools/call"}
        for name, status in (
            ("get_options", 200),
            ("=?base64?Z2V0X29wdGlvbnM=?=", 200),
            ("=?base64?!?=", 400),
            ("get_asset", 400),
        ):
            with self.subTest(name):
                response = self.request(
                    "tools/call", params, **headers, **{"Mcp-Name": name}
                )
                self.assertEqual(response.status_code, status)
        self.assertEqual(response.json()["error"]["code"], -32020)

    def test_unknown_version(self):
        response = self.request("tools/list", **{"MCP-Protocol-Version": "1900-01-01"})
        self.assertEqual(response.status_code, 400)
        error = response.json()["error"]
        self.assertEqual(error["code"], -32022)
        self.assertIn(VERSION, error["data"]["supported"])

    def test_invalid_messages(self):
        for body in ("{", "[]", '{"id": 1}', '{"id": 1, "method": "a", "params": [1]}'):
            with self.subTest(body):
                self.assertEqual(self.send(body).status_code, 400)

    def test_unknown_tool(self):
        response = self.request("tools/call", {"name": "nothing"})
        self.assertEqual(response.json()["error"]["code"], -32602)

    def test_unexpected_error(self):
        with (
            mock.patch(
                "mcp_server.views.call_tool", side_effect=RuntimeError("secret")
            ),
            self.assertLogs("mcp_server.views", "ERROR"),
        ):
            response = self.request("tools/call", {"name": "get_options"})
        self.assertEqual(response.status_code, 500)
        self.assertNotContains(response, "secret", status_code=500)


class ToolsTest(McpTestCase):
    def setUp(self):
        super().setUp()
        self.color = AssetProperty.objects.create(
            name="Kleur",
            slug="kleur",
            property_type="dropdown",
            dropdown_options='["Rood", "Bruin"]',
        )
        self.color.categories.add(self.violins)
        self.contact = Contact.objects.create(first_name="Jan", last_name="Jansen")

    def test_check_arguments(self):
        self.assertIn("required", self.call_with_error("get_asset"))
        self.assertIn("Unknown", self.call_with_error("get_options", other=1))
        self.assertIn("string", self.call_with_error("get_asset", number=1))
        error = self.call_with_error("search_assets", page=True)
        self.assertIn("integer", error)
        self.assertIn("integer", self.call_with_error("search_assets", size=["a"]))
        self.assertIn("one of", self.call_with_error("search_assets", sort="a"))

    def test_get_options(self):
        options = self.call("get_options")
        self.assertIn({"id": self.cellos.pk, "name": "Cellos"}, options["categories"])
        self.assertIn(
            {"id": self.cupboard.pk, "name": "Shop › Cupboard"}, options["locations"]
        )
        self.assertEqual(options["properties"][0]["options"], ["Rood", "Bruin"])

    def test_search(self):
        self.create_asset("V1", location=self.cupboard, listing_price=100)
        self.create_asset("V2", status="sold")
        self.create_asset("C1", category=self.cellos, listing_price=500)

        def search(**arguments):
            result = self.call("search_assets", **arguments)
            self.assertEqual(result["count"], len(result["assets"]))
            return [asset["number"] for asset in result["assets"]]

        self.assertCountEqual(search(), ["V1", "C1"])
        self.assertEqual(search(query="v 1"), ["V1"])
        self.assertEqual(search(category=[self.cellos.pk]), ["C1"])
        self.assertEqual(search(location=[self.shop.pk]), ["V1"])
        self.assertEqual(search(status=["sold"]), ["V2"])
        self.assertEqual(search(min_price=100.5), ["C1"])
        self.assertEqual(search(sort="price"), ["V1", "C1"])
        self.assertIn("status", self.call_with_error("search_assets", status=["a"]))
        self.assertIn("contact", self.call_with_error("search_assets", contact=0))
        self.assertIn(
            "property", self.call_with_error("search_assets", properties={"a": "b"})
        )

    def test_search_in_pages(self):
        for number in range(27):
            self.create_asset(f"V{number}")
        result = self.call("search_assets", page=2, sort="name")
        self.assertEqual(result["count"], 27)
        self.assertEqual([a["number"] for a in result["assets"]], ["V25", "V26"])

    def test_search_query_count(self):
        self.create_asset("V1", location=self.cupboard)
        with CaptureQueriesContext(connection) as context:
            self.call("search_assets")
        for number in range(2, 9):
            self.create_asset(f"V{number}", location=self.cupboard)
        with self.assertNumQueries(len(context.captured_queries)):
            self.call("search_assets")

    def test_get_asset(self):
        self.create_asset("V1", listing_price="1250.50", location=self.attic)
        asset = self.call("get_asset", number="v 1")
        self.assertEqual(asset["listing_price"], "1250.50")
        self.assertEqual(asset["location"], "Attic")
        self.assertEqual(asset["timeline"][0]["status"], "available")
        self.assertTrue(asset["url"].startswith("http://localhost:8000/new/"))
        self.assertIn("V9", self.call_with_error("get_asset", number="V9"))

    def test_search_contacts(self):
        self.assertEqual(
            self.call("search_contacts", query="jan jansen")[0]["id"], self.contact.pk
        )
        self.assertEqual(self.call("search_contacts", query="jan piet"), [])

    def test_create_asset(self):
        asset = self.call(
            "create_asset",
            name="v 12",
            category=self.violins.pk,
            collection=self.collection.pk,
            status="available",
            location=self.attic.pk,
            listing_price=99.5,
            start_date="2026-02-03",
            properties={"kleur": "Rood"},
        )
        self.assertEqual(asset["number"], "V 12")
        self.assertEqual(asset["listing_price"], "99.50")
        self.assertEqual(asset["properties"], {"kleur": "Rood"})
        self.assertEqual(asset["timeline"][0]["date"], "2026-02-03")

    def test_create_nothing_if_something_is_wrong(self):
        details = {
            "category": self.violins.pk,
            "collection": self.collection.pk,
            "status": "available",
        }
        error = self.call_with_error(
            "create_asset", name="V1", properties={"kleur": "Paars"}, **details
        )
        self.assertIn("kleur", error)
        self.assertFalse(Asset.objects.exists())
        self.create_asset("V1")
        self.assertIn(
            "name", self.call_with_error("create_asset", name="V1", **details)
        )

    def test_update_only_what_is_given(self):
        self.create_asset(
            "V1",
            location=self.attic,
            location_nr=3,
            listing_price="1250.50",
            size=self.size,
            start_date=date(2020, 1, 2),
        )
        asset = self.call("update_asset", number="V1", description="Stradivarius")
        self.assertEqual(asset["description"], "Stradivarius")
        self.assertEqual(asset["listing_price"], "1250.50")
        self.assertEqual(asset["location_nr"], 3)
        self.assertEqual(asset["size"], "4/4")
        self.assertEqual(asset["start_date"], "2020-01-02")
        asset = self.call("update_asset", number="V1", location=self.shop.pk)
        self.assertEqual((asset["location"], asset["location_nr"]), ("Shop", None))
        asset = self.call("update_asset", number="V1", listing_price=None)
        self.assertIsNone(asset["listing_price"])

    def test_update_properties(self):
        self.create_asset("V1")
        asset = self.call("update_asset", number="V1", properties={"kleur": "Bruin"})
        self.assertEqual(asset["properties"], {"kleur": "Bruin"})
        asset = self.call("update_asset", number="V1", properties={"kleur": ""})
        self.assertEqual(asset["properties"], {})

    def test_update_what_cannot_be_changed(self):
        self.create_asset("V1", status="sold", moneybird_asset_id=1)
        self.assertIn(
            "location",
            self.call_with_error("update_asset", number="V1", location=self.shop.pk),
        )
        self.assertIn(
            "Moneybird",
            self.call_with_error("update_asset", number="V1", purchase_value_asset=1),
        )
        self.assertIn(
            "owner_name",
            self.call_with_error("update_asset", number="V1", owner_name="Jan"),
        )

    def test_update_owner(self):
        others = Collection.objects.create(name="Others", is_ours=False)
        self.create_asset("R1", collection=others)
        asset = self.call("update_asset", number="R1", owner_name="Jan")
        self.assertEqual(asset["owner_name"], "Jan")

    def test_new_collection_with_owner(self):
        others = Collection.objects.create(name="Others", is_ours=False)
        self.create_asset("V1")
        arguments = {"number": "V1", "collection": others.pk, "owner_name": "Jan"}
        asset = self.call("update_asset", **arguments)
        self.assertEqual((asset["collection"], asset["owner_name"]), ("Others", "Jan"))

    def test_new_number_on_moneybird(self):
        self.create_asset("V1", moneybird_asset_id=1)
        with mock.patch.object(Asset, "update_on_moneybird") as update:
            self.call("update_asset", number="V1", description="Something")
            update.assert_not_called()
            asset = self.call("update_asset", number="V1", name="V2")
            update.assert_called_once()
            self.assertEqual(asset["number"], "V2")
            update.side_effect = RuntimeError("no connection")
            asset = self.call("update_asset", number="V2", name="V3")
        self.assertIn("no connection", asset["warning"])
        self.assertEqual(asset["number"], "V3")

    def test_hand_out_and_take_back(self):
        self.create_asset("V1", location=self.attic)
        asset = self.call(
            "change_status",
            number="V1",
            status="issued_rent",
            contact=self.contact.pk,
            date="2026-02-01",
            comments="Tot de zomer",
        )
        self.assertEqual(asset["holder"], str(self.contact))
        self.assertIsNone(asset["location"])
        self.assertEqual(asset["timeline"][0]["comments"], "Tot de zomer")
        found = self.call("search_assets", contact=self.contact.pk)
        self.assertEqual(found["count"], 1)
        asset = self.call(
            "change_status", number="V1", status="available", location=self.shop.pk
        )
        self.assertEqual(asset["location"], "Shop")
        self.assertEqual(asset["status_since"], str(timezone.localdate()))

    def test_change_status_in_the_past(self):
        self.create_asset("V1")
        asset = self.call(
            "change_status", number="V1", status="sold", date="2025-01-01"
        )
        self.assertIn("warning", asset)
        self.assertEqual(asset["status"], "available")

    def test_change_status_wrongly(self):
        self.create_asset("V1")
        for arguments in (
            {"status": "lost"},
            {"status": "sold", "contact": 0},
            {"status": "sold", "date": "yesterday"},
            {"status": "sold", "location": self.shop.pk},
        ):
            with self.subTest(arguments):
                self.call_with_error("change_status", number="V1", **arguments)
        self.assertEqual(Asset.objects.get().status_changes.count(), 1)

    def test_add_remark(self):
        self.create_asset("V1")
        asset = self.call("add_remark", number="V1", remark=" Nieuwe snaren ")
        self.assertIn(
            "Nieuwe snaren", [event.get("remark") for event in asset["timeline"]]
        )
        self.call_with_error("add_remark", number="V1", remark=" ")

    def test_delete_mistakes(self):
        self.create_asset("V1")
        self.create_asset("V2")
        self.call("add_remark", number="V1", remark="Wrong")
        asset = self.call("change_status", number="V1", status="sold")
        ids = {event["kind"]: event["id"] for event in reversed(asset["timeline"])}
        for kind in ("status", "remark"):
            mistake = {"kind": kind, "id": ids[kind]}
            self.call_with_error("delete_from_timeline", number="V2", **mistake)
            asset = self.call("delete_from_timeline", number="V1", **mistake)
        self.assertEqual(asset["status"], "available")
        self.assertEqual([event["kind"] for event in asset["timeline"]], ["status"])

    def test_suggest_numbers(self):
        for number in (11, 12):
            self.create_asset(f"V{number}")
        self.assertEqual(
            self.call("suggest_asset_numbers", category=self.violins.pk),
            [{"number": "V13", "last": "V12"}],
        )
        self.call_with_error("suggest_asset_numbers", category=0)
        self.call_with_error("suggest_asset_numbers", category=self.violins.pk, size=0)

    def test_log(self):
        self.create_asset("V1", location=self.attic, listing_price=100)

        def get_logged(name, /, **arguments):
            with self.assertLogs("mcp_server.changes", "INFO") as logs:
                self.call(name, **arguments)
            use, *changes = [record.getMessage() for record in logs.records]
            self.assertTrue(use.startswith(f"admin uses {name}: "), use)
            self.assertEqual(json.loads(use.split(": ", 1)[1]), arguments)
            return [json.loads(change.split(": ", 1)[1]) for change in changes]

        self.assertEqual(get_logged("get_asset", number="V1"), [])
        (changes,) = get_logged("update_asset", number="V1", listing_price=50)
        self.assertEqual(changes, {"listing_price": {"old": "100.00", "new": "50.00"}})
        (changes,) = get_logged("add_remark", number="V1", remark="Two\nlines")
        (event,) = changes["timeline"]["added"]
        (changes,) = get_logged(
            "delete_from_timeline", number="V1", kind="remark", id=event["id"]
        )
        self.assertEqual(changes, {"timeline": {"removed": [event], "added": []}})
        self.assertEqual(event["remark"], "Two\nlines")
        (changes,) = get_logged("change_status", number="V1", status="sold")
        self.assertEqual(changes["location"], {"old": "Attic", "new": None})

    def test_log_of_a_refusal(self):
        with self.assertLogs("mcp_server.changes", "INFO") as logs:
            self.call_with_error("add_remark", number="V9", remark="a")
        self.assertIn("could not use add_remark", logs.output[-1])
