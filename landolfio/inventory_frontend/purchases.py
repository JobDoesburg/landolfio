from django.db.models import Exists, Min, OuterRef, Q
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from inventory.models.asset import Asset, AssetStates
from inventory.models.purchase import Purchase, PurchaseItem
from inventory.models.status_change import StatusChange
from inventory.purchasing import update_purchase_values
from inventory_frontend.queries import with_current_status
from inventory_frontend.status_actions import ARCHIVED_STATES

EXPECTED_STATES = (
    AssetStates.TO_BE_DELIVERED,
    AssetStates.PLACEHOLDER,
    AssetStates.UNKNOWN,
)


def format_amount(amount):
    return f"€{number_format(amount, 2, use_l10n=True, force_grouping=True)}"


def get_items():
    """The purchased instruments that count now, so no practice after the trial."""
    return PurchaseItem.objects.filter(purchase__in=Purchase.objects.current())


def get_purchases():
    return (
        Purchase.objects.current()
        .prefetch_related(
            "items__category",
            "items__size",
            "items__asset__collection",
            "items__asset__earlier_periods",
            "items__earlier_period",
            "documents",
        )
        .select_related("collection", "contact", "sale")
    )


def get_awaited_assets():
    """Assets that are still to be delivered, of which no purchase is known."""
    return (
        with_current_status(Asset.objects.all())
        .filter(effective_status=AssetStates.TO_BE_DELIVERED)
        .exclude(Exists(get_items().filter(asset=OuterRef("pk"))))
        .select_related("category", "size")
        .order_by("name")
    )


def group_items(items):
    """Count instruments that are the same, such as 3 violins 4/4."""
    groups = {}
    for item in items:
        name = " ".join(
            filter(
                None,
                (
                    item.category.name_singular if item.category else item.description,
                    item.size.name if item.size else "",
                ),
            )
        )
        groups[name] = groups.get(name, 0) + 1
    return [{"name": name, "count": count} for name, count in groups.items()]


def describe_moneybird(purchase, item, cost):
    """Whether an instrument is on Moneybird, for the amount that it cost."""
    if purchase.is_trial or not (item.asset or purchase).collection.commerce:
        return {"state": "not_applicable", "label": ""}
    if item.earlier_period_id:
        return {"state": "linked", "label": _("on Moneybird")}
    if item.delivered_on is None or item.asset is None:
        return {"state": "waiting", "label": _("not delivered yet")}
    if not item.asset.moneybird_asset_id:
        return {"state": "missing", "label": _("not on Moneybird yet")}
    if cost is not None and item.asset.purchase_value_asset != cost:
        return {
            "state": "different",
            "label": _("%(amount)s on Moneybird")
            % {"amount": format_amount(item.asset.purchase_value_asset or 0)},
        }
    return {"state": "linked", "label": _("on Moneybird")}


def is_buy_back(item):
    """Whether an instrument was ours before this purchase."""
    if item.asset is None:
        return False
    if item.delivered_on is None or item.purchase.is_trial:
        return item.asset.current_status in ARCHIVED_STATES
    return any(
        period.ended_on is None or period.ended_on <= item.delivered_on
        for period in item.asset.earlier_periods.all()
    )


def mark_same_items(items):
    """Add to the first of several equal instruments how many of them there are."""
    groups = {}
    for item in items:
        key = (item.category_id, item.size_id, item.description)
        if item.is_buy_back:
            key = item.pk
        groups.setdefault(key, []).append(item)
    for number, group in enumerate(groups.values()):
        for item in group:
            item.same_key = number
            item.same_count = 0
        if len(group) > 1:
            group[0].same_count = len(group)


def count_text(singular, plural, items):
    return ngettext(singular, plural, len(items)) % {"count": len(items)}


def find_missing_payment(purchase):
    if not purchase.paid_on:
        return [_("it is not filled in yet when this was paid")]
    if purchase.is_foreign and purchase.paid_amount is None:
        return [_("it is not known yet how many euros this cost")]
    return []


def find_missing_invoice(purchase, items):
    missing = []
    without_price = [item for item in items if item.price is None]
    if without_price:
        missing.append(
            count_text(
                "%(count)s instrument has no price yet",
                "%(count)s instruments have no price yet",
                without_price,
            )
        )
    if not purchase.documents.all():
        missing.append(_("the invoice or receipt is not added yet"))
    if not purchase.invoice_date:
        missing.append(_("the date of the invoice is missing"))
    return missing


def build_steps(purchase, items, missing_payment, missing_invoice):
    """The steps from ordering to the bookkeeping, and which of them are done."""
    steps = [
        {"icon": "fa-cart-shopping", "label": _("Ordered"), "done": True},
        {"icon": "fa-credit-card", "label": _("Paid"), "done": not missing_payment},
        {
            "icon": "fa-box-open",
            "label": _("Delivered"),
            "done": not purchase.awaited,
            "detail": _("%(done)s of %(all)s")
            % {"done": len(purchase.delivered), "all": len(items)},
        },
        {"icon": "fa-file-invoice", "label": _("Invoice"), "done": not missing_invoice},
    ]
    for_moneybird = [i for i in items if i.moneybird["state"] != "not_applicable"]
    if for_moneybird:
        linked = sum(item.moneybird["state"] == "linked" for item in for_moneybird)
        steps.append(
            {
                "icon": "fa-building-columns",
                "label": _("Moneybird"),
                "done": linked == len(for_moneybird),
                "detail": _("%(done)s of %(all)s")
                % {"done": linked, "all": len(for_moneybird)},
            }
        )
    return steps


def describe_purchase(purchase):
    """Add to a purchase what is done, and in words what still has to be done."""
    costs = purchase.get_costs()
    rows = list(purchase.items.all())
    for item in rows:
        item.purchase = purchase
        item.cost = costs.get(item.pk)
        item.moneybird = describe_moneybird(purchase, item, item.cost)
        item.is_buy_back = is_buy_back(item)
    items = [item for item in rows if not item.is_cancelled]
    is_complete = items and len(costs) == len(items)
    purchase.cost_total = sum(costs.values()) if is_complete else None
    mark_same_items(items)
    purchase.rows = rows
    purchase.groups = group_items(items)
    purchase.awaited = [item for item in items if item.is_awaited]
    purchase.delivered = [item for item in items if item.delivered_on]
    purchase.to_book = [
        item
        for item in purchase.delivered
        if item.moneybird["state"] in ("missing", "different")
    ]
    purchase.can_be_deleted = not hasattr(purchase, "sale") and (
        purchase.is_trial or not purchase.delivered
    )
    mark_numbering(purchase.awaited)

    missing_payment = find_missing_payment(purchase)
    missing_invoice = find_missing_invoice(purchase, items)
    purchase.missing = [*missing_payment]
    if purchase.awaited:
        purchase.missing.append(
            count_text(
                "%(count)s instrument is not delivered yet",
                "%(count)s instruments are not delivered yet",
                purchase.awaited,
            )
        )
    purchase.missing += missing_invoice
    if purchase.to_book:
        purchase.missing.append(
            count_text(
                "%(count)s instrument is not right on Moneybird yet",
                "%(count)s instruments are not right on Moneybird yet",
                purchase.to_book,
            )
        )
    purchase.steps = build_steps(purchase, items, missing_payment, missing_invoice)
    return purchase


def mark_numbering(awaited):
    """Mark the first of several equal instruments, from which to number the rest."""
    groups = {}
    for item in awaited:
        if item.asset is None:
            groups.setdefault((item.category_id, item.size_id), []).append(item)
    for number, group in enumerate(groups.values()):
        for item in group:
            item.number_key = number
        group[0].can_number_on = len(group) > 1


def get_open_purchases():
    """The purchases that are still to be delivered, and those still to be booked."""
    on_the_way, to_book = [], []
    for purchase in get_purchases().filter(finished_on__isnull=True):
        awaited = any(item.is_awaited for item in purchase.items.all())
        (on_the_way if awaited else to_book).append(purchase)
    return on_the_way, to_book


def count_open_purchases():
    awaited = PurchaseItem.objects.filter(
        purchase=OuterRef("pk"), delivered_on__isnull=True, is_cancelled=False
    )
    purchases = Purchase.objects.current().filter(finished_on__isnull=True)
    on_the_way = purchases.filter(Exists(awaited)).count()
    return {"on_the_way": on_the_way, "to_book": purchases.count() - on_the_way}


def search_purchases(purchases, query):
    for word in query.split():
        items = PurchaseItem.objects.filter(purchase=OuterRef("pk")).filter(
            Q(asset__name__iexact=word)
            | Q(number__iexact=word)
            | Q(description__icontains=word)
            | Q(category__name_singular__icontains=word)
        )
        purchases = purchases.filter(
            Q(supplier__icontains=word)
            | Q(invoice_number__icontains=word)
            | Exists(items)
        )
    return purchases


def get_previous_owner(asset):
    """To whom a sold asset was sold, who is probably the one we buy it back from."""
    change = (
        asset.status_changes.filter(new_status=AssetStates.SOLD)
        .select_related("contact")
        .order_by("-status_date", "-created_at")
        .first()
    )
    return change.contact if change else None


def find_assets_in_purchase(assets, purchase=None):
    """
    The assets that are already part of a purchase.

    What was sold can be bought back, unless that is what the other purchase is for.
    """
    items = get_items().filter(asset__in=assets, earlier_period__isnull=True)
    awaited = Q(delivered_on__isnull=True, is_cancelled=False)
    if purchase:
        awaited |= Q(purchase=purchase)
    in_purchase = set(items.exclude(is_cancelled=True).values_list("asset", flat=True))
    is_awaited = set(items.filter(awaited).values_list("asset", flat=True))
    return [
        asset
        for asset in assets
        if asset.pk in is_awaited
        or asset.pk in in_purchase
        and asset.current_status not in ARCHIVED_STATES
    ]


def add_items(purchase, lines, assets=(), is_extra=False):
    """Add the lines and existing assets, with their prices, to a purchase."""
    items = [
        PurchaseItem(purchase=purchase, is_extra=is_extra, **values)
        for line in lines
        for values in line.get_items()
    ]
    for asset, price in assets:
        items.append(
            PurchaseItem(
                purchase=purchase,
                category=asset.category,
                size=asset.size,
                price=price,
                asset=asset,
                delivered_on=get_delivery_date(asset),
            )
        )
    PurchaseItem.objects.bulk_create(items)
    update_purchase_values(purchase)


def get_delivery_date(asset):
    """Since when an asset is ours, or None if it still has to come in."""
    if asset.current_status in (*ARCHIVED_STATES, *EXPECTED_STATES):
        return None
    first = StatusChange.objects.filter(asset=asset).exclude(
        new_status__in=EXPECTED_STATES
    )
    return (
        asset.start_date
        or first.aggregate(first=Min("status_date"))["first"]
        or timezone.localdate(asset.created_at)
    )


def delete_purchase(purchase):
    for document in purchase.documents.all():
        document.delete()
    purchase.delete()
