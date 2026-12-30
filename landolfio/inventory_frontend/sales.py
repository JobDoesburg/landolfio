"""What is sold to whom, and what still has to be done for it."""

from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils.translation import gettext as _

from inventory.models.collection import Collection
from inventory.models.purchase import Purchase, PurchaseKinds, round_to_cents
from inventory.models.sale import Sale, SaleItem
from inventory.moneybird_invoices import build_sales_invoice
from inventory_frontend.purchases import add_items, describe_purchase

VAT_SHARE = Decimal(21) / Decimal(121)


def get_sales():
    return (
        Sale.objects.current()
        .select_related("contact", "trade_in__collection", "trade_in__contact")
        .prefetch_related(
            "items__asset__collection",
            "trade_in__items__category",
            "trade_in__items__size",
            "trade_in__items__asset__collection",
            "trade_in__items__asset__earlier_periods",
            "trade_in__items__earlier_period",
            "trade_in__documents",
        )
    )


def search_sales(sales, query):
    for word in query.split():
        items = SaleItem.objects.filter(sale=OuterRef("pk")).filter(
            Q(description__icontains=word) | Q(asset__name__iexact=word)
        )
        sales = sales.filter(
            Q(customer__icontains=word) | Q(email__icontains=word) | Exists(items)
        )
    return sales


def find_assets_in_sale(assets, sale=None):
    """The assets that are already part of a sale that is not finished."""
    items = SaleItem.objects.filter(
        asset__in=assets, sale__in=Sale.objects.current().filter(finished_on=None)
    )
    if sale:
        items = items.exclude(sale=sale)
    pks = set(items.values_list("asset", flat=True))
    return [asset for asset in assets if asset.pk in pks]


def describe_asset(asset):
    kind = asset.category.name_singular.capitalize() if asset.category else ""
    parts = (kind, asset.size, asset.description, asset.name)
    return " ".join(str(part) for part in parts if part)


def save_items(sale, assets, lines):
    """Replace what is sold by these assets, with their prices, and other things."""
    sale.items.all().delete()
    items = [
        SaleItem(
            sale=sale,
            asset=asset,
            description=describe_asset(asset)[:255],
            price=price,
            is_margin=asset.is_margin_asset,
        )
        for asset, price in assets
    ]
    items += [
        SaleItem(
            sale=sale,
            description=line.cleaned_data["extra_description"],
            price=line.cleaned_data["extra_price"],
        )
        for line in lines
    ]
    for item in items:
        item.save()


def save_trade_in(sale, lines):
    """What the customer trades in is a purchase, that is paid with the sale."""
    if not lines:
        return
    collection = (
        Collection.objects.filter(is_ours=True).order_by("-commerce", "pk").first()
    )
    with transaction.atomic():
        if sale.trade_in is None:
            sale.trade_in = Purchase.objects.create(
                supplier=sale.customer,
                contact=sale.contact,
                kind=PurchaseKinds.PRIVATE,
                collection=collection,
                ordered_on=sale.sold_on,
                paid_on=sale.sold_on,
                created_by=sale.created_by,
                is_trial=sale.is_trial,
            )
            sale.save(update_fields=["trade_in"])
        add_items(sale.trade_in, lines)


def describe_sale(sale):
    """Add to a sale what is done, and in words what still has to be done."""
    items = list(sale.items.all())
    sale.rows = items
    sale.invoice = build_sales_invoice(sale)
    with_vat = sum(
        (item.price for item in items if not item.is_margin and not is_of_others(item)),
        Decimal(0),
    )
    sale.vat = round_to_cents(with_vat * VAT_SHARE)
    sale.of_others = [item.asset for item in items if is_of_others(item)]
    sale.change = -sale.to_pay if sale.to_pay < 0 else None
    sale.missing = []
    sale.steps = [
        {"icon": "fa-tag", "label": _("Sold"), "done": True},
        {"icon": "fa-credit-card", "label": _("Paid"), "done": bool(sale.paid_on)},
    ]
    if not sale.paid_on:
        sale.missing.append(_("the customer has not paid yet"))
    if sale.trade_in:
        describe_purchase(sale.trade_in)
        sale.steps.append(
            {
                "icon": "fa-right-left",
                "label": _("Trade-in"),
                "done": not sale.trade_in.awaited,
            }
        )
        if sale.trade_in.awaited:
            sale.missing.append(_("the trade-in has no number yet"))
    return sale


def is_of_others(item):
    return item.asset is not None and not item.asset.collection.is_ours
