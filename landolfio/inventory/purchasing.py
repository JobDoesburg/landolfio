"""What a purchase means for the assets: what they cost, and since when they are ours."""

from django.db import transaction

from inventory.models.purchase import AssetPeriod, Purchase, PurchaseItem
from inventory.numbers import get_asset_numbers, normalize_asset_name


def get_used_numbers():
    """The numbers of the assets, and those that purchases that count now will use."""
    used = get_asset_numbers()
    items = PurchaseItem.objects.filter(
        purchase__in=Purchase.objects.current(), asset__isnull=True
    ).exclude(number="")
    for number in items.values_list("number", flat=True):
        used.setdefault(normalize_asset_name(number), [])
    return used


def start_new_period(asset):
    """
    Keep what we know about the time that a sold asset was ours, and start afresh.

    The asset is new on Moneybird when it is bought back, while it keeps its number,
    photos and history here.
    """
    ended_on = (
        asset.status_changes.filter(new_status=asset.current_status)
        .order_by("-status_date", "-created_at")
        .values_list("status_date", flat=True)
        .first()
    )
    values = {
        "started_on": asset.start_date,
        "ended_on": ended_on,
        "purchase_value": asset.purchase_value_asset,
        "current_value": asset.current_value,
        "is_margin_asset": asset.is_margin_asset,
        "disposal": asset.disposal,
        "moneybird_asset_id": asset.moneybird_asset_id,
        "moneybird_data": asset.moneybird_data,
    }
    asset.start_date = None
    asset.purchase_value_asset = None
    asset.current_value = None
    asset.disposal = None
    asset.moneybird_asset_id = None
    asset.moneybird_data = None
    with transaction.atomic():
        asset.save()
        period = AssetPeriod.objects.create(asset=asset, **values)
        for item in asset.purchase_items.filter(
            delivered_on__isnull=False, earlier_period__isnull=True
        ):
            item.earlier_period = period
            item.save(update_fields=["earlier_period"])
    return period


def update_purchase_values(purchase):
    """Write what the delivered assets cost to the assets, if not on Moneybird yet."""
    if purchase.is_trial:
        return
    costs = purchase.get_costs()
    items = purchase.items.filter(
        delivered_on__isnull=False,
        earlier_period__isnull=True,
        asset__isnull=False,
        asset__moneybird_asset_id__isnull=True,
    ).select_related("asset__collection")
    for item in items:
        asset = item.asset
        values = {
            "start_date": purchase.invoice_date or item.delivered_on,
            "is_margin_asset": purchase.is_margin or not asset.collection.commerce,
            "purchase_value_asset": costs.get(item.pk, asset.purchase_value_asset),
        }
        if any(getattr(asset, name) != value for name, value in values.items()):
            for name, value in values.items():
                setattr(asset, name, value)
            asset.save()
