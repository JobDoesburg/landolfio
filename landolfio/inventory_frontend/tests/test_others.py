from inventory.models.asset import Asset
from inventory.models.collection import Collection
from inventory_frontend.tests.base import FrontendTestCase


class OthersTest(FrontendTestCase):
    def setUp(self):
        super().setUp()
        self.others = Collection.objects.create(
            name="Consignment", commerce=False, is_ours=False
        )

    def register(self, **data):
        return self.client.post(
            self.url("register"),
            {
                "category": self.violins.pk,
                "collection": self.others.pk,
                "description": "Labberté",
                "owner_name": "J. Owner",
                "is_here": "1",
            }
            | data,
        )

    def test_number_is_given_automatically(self):
        for name in ("R105", "R9", "R92-VJ09", "RX300"):
            self.create_asset(name, collection=self.others)
        response = self.register(take_photos="1")
        asset = Asset.objects.get(name="R106")
        self.assertRedirects(response, self.url("photo_session", asset.pk))
        self.assertEqual(asset.current_status, "available")
        self.register(name=" lb  12 ", is_here="0")
        asset = Asset.objects.get(name="LB 12")
        self.assertEqual(asset.current_status, "unknown")
        self.assertContains(self.register(name="LB 12"), "is-invalid", count=0)
        self.assertEqual(Asset.objects.filter(name="LB 12").count(), 1)
        self.register(collection=self.collection.pk)
        self.assertFalse(Asset.objects.filter(collection=self.collection).exists())

    def test_list_and_detail(self):
        self.register()
        self.register(is_here="0", owner_name="")
        here, elsewhere = Asset.objects.order_by("created_at")
        page = self.client.get(self.url("others"))
        group = page.context["groups"][0]
        self.assertEqual(group["here"], [here])
        self.assertEqual(group["elsewhere"], [elsewhere])
        page = self.client.get(self.url("detail", here.pk))
        self.assertContains(page, "Van J. Owner")
        self.assertNotContains(page, "Aankoopprijs")
        page = self.client.get(self.url("detail", elsewhere.pk))
        self.assertContains(page, "Van anderen")
        self.assertEqual(self.get_names({"q": "owner"}), [here.name])
        form = self.client.get(self.url("update", here.pk)).context["form"]
        self.assertIn("owner_name", form.fields)

    def test_old_number_still_works(self):
        self.create_asset("R127", collection=self.others)
        self.assertEqual(self.get_names({"q": "registratie127"}), ["R127"])
        self.assertEqual(self.get_names({"q": "Registratie 127"}), ["R127"])
        page = self.client.get(self.url("in_house"), {"q": "registratie127"})
        self.assertContains(page, "<strong>R127</strong>", html=True)

    def test_ownership_is_marked(self):
        private = Collection.objects.create(name="Private", commerce=False)
        self.create_asset("V1")
        self.create_asset("V2", collection=private)
        self.create_asset("V3", collection=self.others, owner_name="<b>Owner")
        for view in ("cards", "table"):
            self.client.post(self.url("list_preferences"), {"view": view})
            page = self.client.get(self.url("list"))
            for icon in ("marker-icon is-private", "marker-icon is-others"):
                self.assertContains(page, icon, count=2)
        page = self.client.get(self.url("in_house"), {"q": "V2"})
        self.assertContains(page, "marker-icon is-private", count=1)
        self.assertContains(page, 'title="Privé"', count=1)
        page = self.client.get(self.url("dashboard"))
        self.assertContains(page, "marker-icon is-private")
        page = self.client.get(self.url("others"))
        self.assertNotContains(page, "marker-icon")
        page = self.client.get(self.url("detail", Asset.objects.get(name="V3").pk))
        self.assertContains(page, "Van &lt;b&gt;Owner")
        suggestions = self.client.get(self.url("autocomplete"), {"q": "V2"})
        self.assertEqual(suggestions.json()[0]["markers"][0]["kind"], "private")

        self.client.post(self.url("customer_mode"))
        page = self.client.get(self.url("list"))
        self.assertNotContains(page, "marker-icon")
        suggestions = self.client.get(self.url("autocomplete"), {"q": "V2"})
        self.assertEqual(suggestions.json()[0]["markers"], [])

    def test_not_for_purchases(self):
        page = self.client.get(self.url("purchase_create"))
        collections = page.context["form"].fields["collection"].queryset
        self.assertNotIn(self.others, collections)

    def test_owner_is_not_for_customers(self):
        self.register()
        self.client.post(self.url("customer_mode"))
        self.assertEqual(self.get_names({"q": "owner"}), [])
        asset = Asset.objects.get()
        page = self.client.get(self.url("detail", asset.pk))
        self.assertNotContains(page, "J. Owner")
