import django.core.validators
from django.db import migrations, models


def keep_vat(apps, schema_editor):
    """Prices that were not marked as including VAT keep the same total."""
    purchases = apps.get_model("inventory", "Purchase").objects
    purchases.exclude(currency="EUR").update(vat="none")
    purchases.filter(prices_include_vat=False).update(vat="none")


def restore_vat(apps, schema_editor):
    purchases = apps.get_model("inventory", "Purchase").objects
    purchases.exclude(vat="included").update(prices_include_vat=False)
    purchases.filter(vat="included").update(prices_include_vat=True)


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0034_keep_apart_and_send_once"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchase",
            name="vat",
            field=models.CharField(
                choices=[
                    ("included", "Including 21% VAT"),
                    ("excluded", "Excluding 21% VAT"),
                    ("none", "No Dutch VAT"),
                ],
                default="included",
                max_length=10,
                verbose_name="VAT in the prices",
            ),
        ),
        migrations.AddField(
            model_name="purchase",
            name="customs_costs",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                max_digits=10,
                validators=[django.core.validators.MinValueValidator(0)],
                verbose_name="import duties and customs clearance, in euros",
            ),
        ),
        migrations.AddField(
            model_name="purchase",
            name="import_vat",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                max_digits=10,
                validators=[django.core.validators.MinValueValidator(0)],
                verbose_name="VAT on the import, in euros",
            ),
        ),
        migrations.AlterField(
            model_name="purchase",
            name="kind",
            field=models.CharField(
                choices=[
                    ("vat", "Shop or supplier"),
                    ("margin", "Margin scheme (used goods)"),
                    ("private", "Private person"),
                ],
                default="vat",
                max_length=10,
                verbose_name="kind of supplier",
            ),
        ),
        migrations.RunPython(keep_vat, restore_vat),
    ]
