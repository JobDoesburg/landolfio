"""Taking what was purchased into the inventory, also if it is not what was ordered."""

from django.db import transaction
from django.utils.translation import gettext as _

from inventory.models.asset import Asset
from inventory.models.purchase import PurchaseItem
from inventory.numbers import get_asset_numbers, normalize_asset_name, suggest_numbers
from inventory.purchasing import (
    get_used_numbers,
    start_new_period,
    update_purchase_values,
)
from inventory_frontend.forms import DeliveredItemForm
from inventory_frontend.status_actions import ARCHIVED_STATES


class ReceiveError(Exception):
    """What was filled in for the instruments that are delivered is not right."""

    def __init__(self, errors):
        super().__init__()
        self.errors = errors


def get_awaited_items(purchase):
    return purchase.items.filter(
        delivered_on__isnull=True, is_cancelled=False
    ).select_related("asset", "category", "size")


def save_draft(purchase, data, choices):
    """Keep the numbers and changes that were typed, without receiving anything yet."""
    for item in get_awaited_items(purchase).filter(asset__isnull=True):
        form = DeliveredItemForm(item, data, choices=choices)
        if form["number"].html_name in data and form.is_valid() and form.has_changed():
            form.save()


def add_suggestions(purchase, items):
    """Suggest the next number for the first instrument of every kind."""
    used = get_used_numbers()
    seen = set()
    for item in items:
        key = (item.category_id, item.size_id)
        if item.asset or not item.category or key in seen:
            continue
        seen.add(key)
        item.suggestions = suggest_numbers(
            item.category, item.size, purchase.collection, used
        )


def read_received(purchase, data):
    """The instruments that were delivered, with the number that each of them gets."""
    received, errors = {}, {}
    taken = get_asset_numbers()
    for number in PurchaseItem.objects.filter(
        purchase=purchase, delivered_on__isnull=False, asset__isnull=True
    ).values_list("number", flat=True):
        taken.setdefault(normalize_asset_name(number), [])
    for item in get_awaited_items(purchase):
        if item.asset:
            if data.get(f"received-{item.pk}"):
                received[item] = item.asset.name
            continue
        if not item.number:
            continue
        key = normalize_asset_name(item.number)
        if not key:
            errors[item.pk] = _("This is not a number.")
        elif key in taken:
            errors[item.pk] = _("This number already exists.")
        elif item.category is None:
            errors[item.pk] = _("Choose what it is first.")
        else:
            taken[key] = [item.pk]
            received[item] = item.number
    if errors:
        raise ReceiveError(errors)
    return received


def receive_items(purchase, received, form):
    """Take the instruments into the inventory, or none of them if one is not right."""
    date = form.cleaned_data["status_date"]
    if purchase.is_trial:
        for item in received:
            item.delivered_on = date
            item.save(update_fields=["delivered_on"])
        return []
    with transaction.atomic():
        errors = {}
        for item, number in received.items():
            asset = item.asset
            if asset is None:
                asset = Asset.objects.create(
                    name=number,
                    category=item.category,
                    size=item.size,
                    description=item.description,
                    collection=purchase.collection,
                )
            elif asset.current_status in ARCHIVED_STATES:
                asset.collection = purchase.collection
                start_new_period(asset)
            if not form.apply(asset):
                errors[item.pk] = _("The status changed after this date already.")
            item.asset = asset
            item.delivered_on = date
            item.save()
        if errors:
            raise ReceiveError(errors)
        update_purchase_values(purchase)
    return [item.asset for item in received]
