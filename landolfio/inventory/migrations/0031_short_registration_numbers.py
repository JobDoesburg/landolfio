import re

from django.db import migrations

LONG = re.compile(r"REGISTRATIE\s*(\d.*)", re.IGNORECASE)
SHORT = re.compile(r"R(\d.*)")


def rename(apps, start, pattern, prefix):
    """Give a second asset with the same number, such as Registratie127, a suffix."""
    assets = apps.get_model("inventory", "Asset").objects
    taken = {name.upper() for name in assets.values_list("name", flat=True)}
    names = assets.filter(name__istartswith=start).order_by("created_at", "pk")
    for pk, old_name in list(names.values_list("pk", "name")):
        match = pattern.fullmatch(old_name.strip())
        if not match:
            continue
        number = name = f"{prefix}{match[1].upper()}"
        copy = 2
        while name in taken:
            name = f"{number}-{copy}"
            copy += 1
        taken.add(name)
        assets.filter(pk=pk).update(name=name)


def shorten(apps, schema_editor):
    rename(apps, "REGISTRATIE", LONG, "R")


def lengthen(apps, schema_editor):
    rename(apps, "R", SHORT, "REGISTRATIE")


class Migration(migrations.Migration):
    dependencies = [("inventory", "0030_collections_that_are_not_ours")]

    operations = [migrations.RunPython(shorten, lengthen)]
