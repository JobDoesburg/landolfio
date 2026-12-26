from django.db import migrations


def mark_collections(apps, schema_editor):
    apps.get_model("inventory", "Collection").objects.filter(
        name__in=("Consignatie", "Overig")
    ).update(is_ours=False)


class Migration(migrations.Migration):
    dependencies = [("inventory", "0029_purchases_and_sales")]

    operations = [migrations.RunPython(mark_collections, migrations.RunPython.noop)]
