from importlib import import_module

from django.apps import apps
from django.test import TestCase

from inventory.models.asset import Asset
from inventory.models.category import Category
from inventory.models.collection import Collection
from inventory.numbers import (
    find_asset_by_number,
    find_assets_by_number,
    get_next_registration_number,
)

migration = import_module("inventory.migrations.0031_short_registration_numbers")


class RegistrationNumbersTest(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Violins", name_singular="Violin")
        self.collection = Collection.objects.create(name="Others", is_ours=False)

    def create(self, *names):
        return [
            Asset.objects.create(
                name=name, category=self.category, collection=self.collection
            )
            for name in names
        ]

    def get_names(self):
        return list(Asset.objects.order_by("created_at").values_list("name", flat=True))

    def test_existing_registrations_get_a_short_number(self):
        names = [
            "Registratie127",
            "REGISTRATIE127",
            "REGISTRATIE92-VJ09",
            "Registratie 9",
            "Registratie zonder nummer",
            "V12",
        ]
        assets = self.create(*names)
        updated_at = assets[0].updated_at
        migration.shorten(apps, None)
        self.assertEqual(
            self.get_names(),
            ["R127", "R127-2", "R92-VJ09", "R9", "Registratie zonder nummer", "V12"],
        )
        assets[0].refresh_from_db()
        self.assertEqual(assets[0].updated_at, updated_at)
        migration.lengthen(apps, None)
        self.assertEqual(self.get_names()[2], "REGISTRATIE92-VJ09")

    def test_find_by_old_and_short_number(self):
        first, second, price, other = self.create(
            "R127", "R92-VJ09", "R55-5000", "5000"
        )
        for text, expected in (
            ("REGISTRATIE127", [first]),
            ("registratie 127, r92", [first, second]),
            ("REGISTRATIE92-VJ09", [second]),
            ("R55", [price]),
            ("R55-5000", [price]),
            ("R127 5000", [first, other]),
        ):
            with self.subTest(text=text):
                self.assertEqual(find_assets_by_number(text), (expected, []))

    def test_next_number(self):
        self.assertEqual(get_next_registration_number(), "R1")
        self.create("R131-22000-2500", "R9", "RX300")
        self.assertEqual(get_next_registration_number(), "R132")

    def test_find_one_asset(self):
        c12, registration, _first, _second = self.create(
            "C12", "R92-VJ09", "R55-1", "R55-2"
        )
        for text, expected in (
            ("c12", c12),
            ("C-12", c12),
            (" C 12 ", c12),
            ("R92", registration),
            ("registratie 92", registration),
            ("R55", None),
            ("C1", None),
            ("-", None),
            ("", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(find_asset_by_number(text), expected)
