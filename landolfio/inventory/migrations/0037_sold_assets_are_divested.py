from django.db import migrations


def mark_sold_as_divested(apps, _schema_editor):
    for name in ("Asset", "AssetPeriod"):
        apps.get_model("inventory", name).objects.filter(
            moneybird_data__disposal__reason="sold"
        ).update(disposal="divested")


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0036_remove_purchase_prices_include_vat"),
    ]

    operations = [
        migrations.RunPython(mark_sold_as_divested, migrations.RunPython.noop),
    ]
