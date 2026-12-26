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
        for name in ("REGISTRATIE105", "Registratie 9", "REGISTRATIE92-VJ09"):
            self.create_asset(name, collection=self.others)
        response = self.register(take_photos="1")
        asset = Asset.objects.get(name="REGISTRATIE106")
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
        self.assertContains(page, "van J. Owner")
        self.assertNotContains(page, "Aankoopprijs")
        page = self.client.get(self.url("detail", elsewhere.pk))
        self.assertContains(page, "niet van ons")
        self.assertEqual(self.get_names({"q": "owner"}), [here.name])
        form = self.client.get(self.url("update", here.pk)).context["form"]
        self.assertIn("owner_name", form.fields)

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
