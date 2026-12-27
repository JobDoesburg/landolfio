from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0035_purchase_vat_and_customs"),
    ]

    operations = [
        migrations.RemoveField(model_name="purchase", name="prices_include_vat"),
    ]
