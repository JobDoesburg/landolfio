from datetime import date, timedelta
from unittest.mock import patch

from accounting.models.contact import Contact
from inventory.models.asset import Asset
from inventory.models.asset_property import (
    AssetProperty,
    AssetPropertyType,
    AssetPropertyValue,
)
from inventory.models.remarks import Remark
from inventory.services import change_status
from inventory_frontend.filters import PUBLIC_PARAMETERS, RESERVED_PARAMETERS
from inventory_frontend.forms import StatusChangeForm
from inventory_frontend.models import SavedView
from inventory_frontend.status_actions import get_all_options
from inventory_frontend.tests.base import FrontendTestCase
from inventory_frontend.views.lists import AssetListView


class StatusGroupTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.create_asset("V1")
        self.create_asset("V2", status="issued_rent")
        self.create_asset("V3", status="issued_loan")
        self.create_asset("V4", status="maintenance_external")
        self.create_asset("V5", status="sold")

    def get_filter(self, **params):
        response = self.client.get(self.url("list"), params)
        asset_filter = response.context["filter"]
        options = {
            option["value"]: option
            for facet in asset_filter.facets
            if facet["name"] == "status"
            for option in facet["options"]
        }
        chips = [(chip["value"], chip["label"]) for chip in asset_filter.chips]
        return options, chips

    def test_a_group_finds_everything_in_it(self):
        for statuses, names in (
            ("issued", {"V2", "V3"}),
            (["issued", "issued_rent"], {"V2", "V3"}),
            (["issued", "available"], {"V1", "V2", "V3"}),
            ("maintenance", {"V4"}),
            ("archived", {"V5"}),
        ):
            self.assertEqual(set(self.get_names({"status": statuses})), names)

    def test_options_are_in_groups(self):
        options, _chips = self.get_filter()
        self.assertEqual(options["issued"]["count"], 2)
        self.assertEqual(options["issued_rent"]["count"], 1)
        self.assertEqual(options["issued_rent"]["group"], "issued")
        self.assertEqual(options["maintenance_external"]["label"], "extern")
        self.assertEqual(options["sold"]["group"], "archived")
        self.assertEqual(options["available"]["group"], "")

    def test_a_group_is_one_chip(self):
        options, chips = self.get_filter(status="issued")
        self.assertTrue(options["issued_loan"]["checked"])
        self.assertEqual(chips, [("issued", "uitgegeven")])
        everything = ["issued_rent", "issued_loan", "issued_unprocessed"]
        options, chips = self.get_filter(status=everything)
        self.assertTrue(options["issued"]["checked"])
        options, chips = self.get_filter(status="maintenance_external")
        self.assertFalse(options["maintenance"]["checked"])
        self.assertEqual(chips, [("maintenance_external", "reparatie extern")])

    def test_forms_show_the_groups(self):
        response = self.client.get(self.url("create"))
        self.assertContains(response, '<optgroup label="Uitgegeven">')
        asset = Asset.objects.get(name="V1")
        response = self.client.get(self.url("detail", asset.pk))
        self.assertContains(response, '<optgroup label="Reparatie">')
        self.assertContains(response, "Reparatie extern</option>")
        choices = StatusChangeForm(assets=[asset]).fields["new_status"].choices
        values = [option["value"] for option in get_all_options()]
        self.assertCountEqual(values, [value for value, _label in choices])


class ListFilterTest(FrontendTestCase):
    def test_pagination_keeps_all_values_of_a_filter(self):
        for i in range(30):
            self.create_asset(f"V{i}")
            self.create_asset(f"C{i}", category=self.cellos)
            self.create_asset(f"B{i}", category=self.basses)
        params = {"category": [self.violins.pk, self.cellos.pk]}
        response = self.client.get(self.url("list"), params)
        self.assertEqual(response.context["paginator"].count, 60)
        self.assertNotContains(response, "list-next")
        params["category"].append(self.basses.pk)
        response = self.client.get(self.url("list"), params)
        link = f"?category={self.violins.pk}&amp;category={self.cellos.pk}"
        link += f"&amp;category={self.basses.pk}&amp;page=2"
        self.assertContains(response, link)
        response = self.client.get(self.url("list"), {**params, "page": 2})
        self.assertEqual(response.context["paginator"].count, 90)

    def test_search_gives_no_duplicates(self):
        asset = self.create_asset("V100")
        for i in range(3):
            Remark.objects.create(asset=asset, remark=f"V100 remark {i}")
            asset.create_status_change(
                new_status="available", status_date=date.today(), comments="V100"
            )
        self.assertEqual(self.get_names({"q": "V100"}), ["V100"])

    def test_search_requires_every_word(self):
        self.create_asset("V1", size=self.size)
        self.create_asset("C1", size=self.size, category=self.cellos)
        self.assertEqual(self.get_names({"q": "violin 4/4"}), ["V1"])

    def test_search_includes_archived_assets(self):
        self.create_asset("V1", status="sold")
        self.assertEqual(self.get_names(), [])
        self.assertEqual(self.get_names({"q": "V1"}), ["V1"])
        self.assertEqual(self.get_names({"status": "sold"}), ["V1"])

    def _create_properties(self):
        brand = AssetProperty.objects.create(name="Brand", slug="brand")
        weight = AssetProperty.objects.create(
            name="Weight", slug="weight", property_type=AssetPropertyType.NUMBER
        )
        for prop in (brand, weight):
            prop.categories.add(self.violins)
        for name, brand_value, weight_value in (
            ("V1", "Jay Haide", "450"),
            ("V2", "Jay Haide", "90"),
            ("V3", "Other", "450"),
        ):
            asset = self.create_asset(name)
            AssetPropertyValue.objects.create(
                asset=asset, property=brand, value=brand_value
            )
            AssetPropertyValue.objects.create(
                asset=asset, property=weight, value=weight_value
            )

    def test_properties_can_be_combined(self):
        self._create_properties()
        self.assertEqual(
            self.get_names({"brand": "haide", "weight_min": "400"}), ["V1"]
        )

    def test_number_properties_are_compared_as_numbers(self):
        self._create_properties()
        self.assertEqual(self.get_names({"weight_max": "100"}), ["V2"])

    def test_facet_counts_match_the_results(self):
        self.create_asset("V1", listing_price=100)
        self.create_asset("V2", listing_price=900)
        self.create_asset("V3", status="sold", listing_price=100)
        self.create_asset("C1", category=self.cellos, listing_price=100)
        params = {"max_value": "500", "category": self.violins.pk}
        response = self.client.get(self.url("list"), params)
        facets = {f["name"]: f["options"] for f in response.context["filter"].facets}
        counts = {option["value"]: option["count"] for option in facets["category"]}
        self.assertEqual(counts[self.violins.pk], 1)
        self.assertEqual(counts[self.cellos.pk], 1)
        self.assertEqual(self.get_names(params), ["V1"])
        self.assertEqual(
            self.get_names({"max_value": "500", "category": self.cellos.pk}), ["C1"]
        )

    def test_location_filter_includes_locations_below_it(self):
        self.create_asset("V1", location=self.cupboard)
        self.create_asset("V2", location=self.attic)
        self.assertEqual(self.get_names({"location": self.shop.pk}), ["V1"])

    def test_price_range_ignores_the_price_filter(self):
        self.create_asset("V1", listing_price=100)
        self.create_asset("V2", listing_price=900)
        response = self.client.get(self.url("list"), {"max_value": "200"})
        self.assertEqual(response.context["filter"].price_range["max"], 900)

    def test_warning_filters(self):
        self.create_asset("V1", listing_price=100, location=self.attic)
        self.create_asset("V2", listing_price=100)
        self.create_asset("V3", location=self.attic)
        self.create_asset("V4", listing_price=100, status="issued_rent")
        self.assertEqual(self.get_names({"warning": "no_location"}), ["V2"])
        self.assertEqual(self.get_names({"warning": "no_price"}), ["V3"])

    def test_holder_and_period_filters(self):
        contact = Contact.objects.create(first_name="Clara", last_name="Schumann")
        rented = self.create_asset("V1")
        returned = self.create_asset("V2")
        for asset in (rented, returned):
            change_status(asset, "issued_rent", date(2026, 2, 1), contact=contact)
        change_status(returned, "available", date(2026, 3, 1), contact=contact)
        self.assertEqual(self.get_names({"holder": contact.pk}), ["V1"])
        self.assertEqual(self.get_names({"status_since_from": "2026-02-15"}), ["V2"])
        self.assertEqual(self.get_names({"status_since_to": "2026-02-15"}), ["V1"])

    def test_age_filter(self):
        self.create_asset("V1", start_date=date.today() - timedelta(days=800))
        self.create_asset("V2", start_date=date.today() - timedelta(days=30))
        self.assertEqual(self.get_names({"min_months": "12"}), ["V1"])

    def test_sorting(self):
        self.create_asset("V10", listing_price=100, location=self.shop)
        self.create_asset("V2", listing_price=300, location=self.cupboard)
        self.create_asset("V1", location=self.attic)
        self.assertEqual(self.get_names({"sort": "name"}), ["V1", "V2", "V10"])
        self.assertEqual(self.get_names({"sort": "price"}), ["V10", "V2", "V1"])
        self.assertEqual(self.get_names({"sort": "-price"}), ["V2", "V10", "V1"])
        for sort in ("location", "status", "status_since", "start_date", "created"):
            self.assertEqual(len(self.get_names({"sort": sort})), 3)
            self.assertEqual(len(self.get_names({"sort": f"-{sort}"})), 3)

    def test_invalid_parameters_are_ignored(self):
        self.create_asset("V1")
        params = {
            "category": "x",
            "min_value": "NaN",
            "max_value": "abc",
            "status_since_from": "2026-13-45",
            "min_months": "-3",
            "holder": "0",
            "sort": "nope",
            "warning": "nope",
            "location": "99999999999999999999",
        }
        self.assertEqual(self.get_names(params), ["V1"])

    def test_chips_remove_one_filter(self):
        self.create_asset("V1")
        params = {"category": [self.violins.pk, self.cellos.pk], "q": "V"}
        response = self.client.get(self.url("list"), params)
        chips = {c["label"]: c["querystring"] for c in response.context["filter"].chips}
        self.assertEqual(chips["Violins"], f"category={self.cellos.pk}&q=V")

    def test_no_price_is_shown_instead_of_zero(self):
        self.create_asset("V1", listing_price=0)
        self.create_asset("V2")
        for view in ("grid", "table"):
            self.client.post(self.url("list_preferences"), {"view": view})
            response = self.client.get(self.url("list"))
            self.assertContains(response, 'class="no-price"', count=2)

    def test_htmx_gets_only_the_results(self):
        self.create_asset("V1")
        response = self.client.get(self.url("list"), headers={"HX-Request": "true"})
        self.assertTemplateNotUsed(response, "list.html")
        self.assertContains(response, "V1")
        self.assertContains(response, 'hx-swap-oob="true"')
        self.assertIn("HX-Request", response["Vary"])
        response = self.client.get(
            self.url("list"),
            headers={
                "HX-Request": "true",
                "HX-History-Restore-Request": "true",
            },
        )
        self.assertTemplateUsed(response, "list.html")

    def test_selection_contains_all_pages(self):
        for i in range(60):
            self.create_asset(f"V{i}")
        self.create_asset("C1", category=self.cellos)
        response = self.client.get(
            self.url("list_selection"), {"category": self.violins.pk}
        )
        self.assertEqual(len(response.json()), 60)

    def test_saved_views(self):
        self.client.post(
            self.url("saved_view_create"),
            {"name": "Cheap", "querystring": "max_value=100&page=3"},
        )
        view = SavedView.objects.get()
        self.assertEqual(view.querystring, "max_value=100")
        self.assertContains(self.client.get(self.url("list")), "Cheap")
        self.client.post(self.url("saved_view_delete", view.pk))
        self.assertFalse(SavedView.objects.exists())

    def test_redirects_stay_on_this_site(self):
        for name in ("list_preferences", "customer_mode"):
            response = self.client.post(
                self.url(name), {"next": "https://example.com/"}
            )
            self.assertEqual(response["Location"], self.url("list"))

    def test_autocomplete_has_no_purchase_value(self):
        self.create_asset("V1", purchase_value_asset=1234)
        response = self.client.get(self.url("autocomplete"), {"q": "V1"})
        self.assertEqual([a["name"] for a in response.json()], ["V1"])
        self.assertNotContains(response, "1234")


@patch.object(AssetListView, "paginate_by", 10)
class EndlessListTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        for number in range(1, 26):
            self.create_asset(f"V{number}")
        self.names = [f"V{number}" for number in range(1, 26)]

    def get_part(self, page, part=None):
        headers = {"HX-Request": "true", "HX-Target": part} if part else {}
        return self.client.get(
            self.url("list"), {"sort": "name", "page": page}, headers=headers
        )

    def assertParts(self, response, previous, following):
        self.assertEqual('id="list-previous"' in response.text, previous)
        self.assertEqual('id="list-next"' in response.text, following)

    def test_whole_list_can_be_loaded_in_both_directions(self):
        for view in ("grid", "table"):
            self.client.post(self.url("list_preferences"), {"view": view})
            for part, pages in (("list-next", (1, 2, 3)), ("list-previous", (3, 2, 1))):
                names = []
                for page in pages:
                    response = self.get_part(page, part)
                    self.assertTemplateUsed(response, "partials/list_items.html")
                    self.assertTemplateNotUsed(response, "partials/list_results.html")
                    self.assertParts(
                        response,
                        part == "list-previous" and page > 1,
                        part == "list-next" and page < 3,
                    )
                    loaded = [asset.name for asset in response.context["assets"]]
                    names = names + loaded if part == "list-next" else loaded + names
                self.assertEqual(names, self.names)

    def test_page_in_the_middle_continues_in_both_directions(self):
        self.assertParts(self.get_part(1), False, True)
        self.assertParts(self.get_part(2), True, True)
        self.assertParts(self.get_part(3), True, False)

    def test_page_after_the_last_page(self):
        for page, count in (("3", 5), ("9", 5), ("x", 10)):
            self.assertEqual(len(self.get_part(page).context["assets"]), count)

    def test_back_from_an_asset_leads_to_its_place_in_the_list(self):
        for name, page in (("V4", ""), ("V15", "&page=2")):
            asset = Asset.objects.get(name=name)
            response = self.client.get(
                self.url("detail", asset.pk), {"list": "sort=name"}
            )
            url = f"{self.url('list')}?sort=name{page}"
            self.assertEqual(response.context["back_url"], f"{url}#asset-{asset.pk}")
            self.assertContains(self.client.get(url), f'id="asset-{asset.pk}"')

    def test_customer_list(self):
        self.client.post(self.url("customer_mode"))
        response = self.get_part(2)
        self.assertTemplateUsed(response, "customer_list.html")
        self.assertParts(response, True, True)
        response = self.get_part(2, "list-next")
        self.assertTemplateNotUsed(response, "customer_list.html")
        self.assertTemplateUsed(response, "partials/customer_card.html")
        self.assertParts(response, False, True)
        self.assertNotContains(response, "select-asset")


class BulkUpdateTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.first = self.create_asset("V1", listing_price=1000)
        self.second = self.create_asset("V2")
        self.rented = self.create_asset("V3", status="issued_rent")

    def post(self, assets, **data):
        ids = ",".join(f'"{asset.pk}"' for asset in assets)
        return self.client.post(
            self.url("bulk_update"), {"asset_ids": f"[{ids}]", **data}, follow=True
        )

    def test_status(self):
        self.post(
            [self.first, self.second],
            action="status",
            new_status="maintenance_in_house",
            status_date="2026-06-01",
            location=self.cupboard.pk,
        )
        for asset in (self.first, self.second):
            asset = Asset.objects.get(pk=asset.pk)
            self.assertEqual(asset.current_status, "maintenance_in_house")
            self.assertEqual(asset.location, self.cupboard)

    def test_many_skipped_assets_are_not_all_named(self):
        rented = [
            self.create_asset(f"R{number}", status="issued_rent")
            for number in range(12)
        ]
        response = self.post(rented, action="location", location=self.attic.pk)
        message = str(list(response.context["messages"])[0])
        self.assertEqual(message.count("R"), 10)
        self.assertTrue(message.endswith("en nog 2 andere"), message)

    def test_location_skips_assets_that_cannot_have_one(self):
        response = self.post(
            [self.first, self.rented], action="location", location=self.attic.pk
        )
        self.assertContains(response, "V3")
        self.first.refresh_from_db()
        self.rented.refresh_from_db()
        self.assertEqual(self.first.location, self.attic)
        self.assertIsNone(self.rented.location)

    def test_price(self):
        self.post(
            [self.first, self.second], action="price", mode="percentage", amount="2.5"
        )
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual(self.first.listing_price, 1025)
        self.assertIsNone(self.second.listing_price)
        self.post([self.second], action="price", mode="amount", amount="250")
        self.second.refresh_from_db()
        self.assertEqual(self.second.listing_price, 250)

    def test_percentage_without_any_price_keeps_the_selection(self):
        response = self.post(
            [self.second], action="price", mode="percentage", amount="5"
        )
        self.assertContains(response, "V2")
        self.assertContains(response, "alert-warning")
        self.assertNotContains(response, "alert-success")
        self.assertContains(response, 'data-clear="false"')

    def test_no_status_change_refuses_a_location_for_a_rented_asset(self):
        response = self.post(
            [self.rented],
            action="status",
            new_status="",
            status_date="2026-06-01",
            location=self.attic.pk,
            comments="test",
        )
        self.assertContains(response, "alert-danger")
        self.rented.refresh_from_db()
        self.assertIsNone(self.rented.location)
        self.assertEqual(self.rented.status_changes.count(), 1)

    def test_invalid_input_changes_nothing(self):
        for data in (
            {"action": "price", "mode": "amount", "amount": "-5"},
            {"action": "price", "mode": "percentage", "amount": "x"},
            {"action": "location", "location": "99999"},
            {"action": "status", "new_status": "nope", "status_date": "2026-01-01"},
            {"action": "nope"},
        ):
            response = self.post([self.first], **data)
            self.assertContains(response, "alert-")
        self.first.refresh_from_db()
        self.assertEqual(self.first.listing_price, 1000)
        self.assertEqual(self.first.status_changes.count(), 1)

    def test_labels(self):
        response = self.client.post(
            self.url("labels"), {"asset_ids": f'["{self.first.pk}"]'}
        )
        tag = self.first.scantags.get()
        self.assertContains(response, tag.pk)
        self.assertContains(response, "data:image/svg+xml")
        self.client.post(self.url("labels"), {"asset_ids": f'["{self.first.pk}"]'})
        self.assertEqual(self.first.scantags.count(), 1)


class CustomerFilterTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.weight = self.create_property("Weight", AssetPropertyType.NUMBER)
        for name, price, grams in (("V1", 1000, "58"), ("V2", 3000, "63")):
            asset = self.create_asset(
                name,
                size=self.size,
                listing_price=price,
                location=self.cupboard if name == "V1" else self.attic,
            )
            AssetPropertyValue.objects.create(
                asset=asset, property=self.weight, value=grams
            )
        self.create_asset("V3", status="issued_rent", listing_price=2000)
        SavedView.objects.create(name="Secret view", querystring="status=sold")
        self.client.post(self.url("customer_mode"))

    def create_property(self, name, property_type):
        prop = AssetProperty.objects.create(name=name, property_type=property_type)
        prop.categories.add(self.violins)
        return prop

    def test_filters(self):
        for params, names in (
            ({"category": [self.violins.pk, self.cellos.pk]}, {"V1", "V2"}),
            ({"category": self.cellos.pk}, set()),
            ({"size": self.size.pk, "min_value": "2000"}, {"V2"}),
            ({"max_value": "2000"}, {"V1"}),
            ({"location": self.shop.pk}, {"V1"}),
            ({"location": self.attic.pk}, {"V2"}),
            ({"weight_min": "60"}, {"V2"}),
            ({"weight_max": "60"}, {"V1"}),
        ):
            self.assertEqual(set(self.get_names(params)), names)
        self.assertEqual(self.get_names({"sort": "-price"}), ["V2", "V1"])

    def test_no_internal_filters(self):
        page = self.client.get(self.url("list"))
        for name in ("category", "size", "location", "min_value", "weight_min"):
            self.assertContains(page, f'name="{name}"')
        for text in (
            'name="status"',
            'name="collection"',
            'name="holder"',
            'name="warning"',
            'name="min_months"',
            "sort=location",
            "Secret view",
            "select-asset",
        ):
            self.assertNotContains(page, text)

    def test_internal_parameters_are_ignored(self):
        self.create_property("Status", AssetPropertyType.STRING)
        self.create_property("Holder", AssetPropertyType.STRING)
        for name in RESERVED_PARAMETERS - PUBLIC_PARAMETERS:
            response = self.client.get(self.url("list"), {name: "1"})
            self.assertEqual(response.context["filter"].params, {})
        response = self.client.get(self.url("list"), {"sort": "location"})
        self.assertEqual(response.context["filter"].sort, "")

    def test_only_the_results_are_updated(self):
        response = self.client.get(
            self.url("list"),
            {"max_value": "2000"},
            headers={"HX-Request": "true", "HX-Target": "list-results"},
        )
        self.assertTemplateNotUsed(response, "app_base.html")
        self.assertContains(response, 'class="customer-card"', count=1)
        self.assertContains(response, "hx-swap-oob")
        self.assertContains(response, "1 instrument")
        self.assertNotContains(response, "eigendom")
        self.assertNotContains(response, "Deze filters bewaren")
