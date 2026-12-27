from django.db import migrations, models

from inventory.numbers import get_asset_numbers, match_numbers


def link(apps, schema_editor):
    """Link the subscriptions to the assets whose numbers are in their reference."""
    AssetSubscription = apps.get_model("inventory", "AssetSubscription")
    subscriptions = apps.get_model("accounting", "Subscription").objects
    numbers = get_asset_numbers(apps.get_model("inventory", "Asset").objects)
    AssetSubscription.objects.bulk_create(
        [
            AssetSubscription(asset_id=asset, subscription_id=subscription)
            for subscription, reference in subscriptions.values_list("pk", "reference")
            for asset in set(match_numbers(reference, numbers)[0])
        ],
        ignore_conflicts=True,
        batch_size=500,
    )


def unlink(apps, schema_editor):
    apps.get_model("inventory", "AssetSubscription").objects.filter(value=None).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0003_remove_estimate_document_style_and_more"),
        ("inventory", "0032_attachment_upload_id"),
    ]

    operations = [
        migrations.AlterField(
            model_name="assetsubscription",
            name="value",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=10,
                null=True,
                verbose_name="value",
            ),
        ),
        migrations.RunPython(link, unlink),
    ]
