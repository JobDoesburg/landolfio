"""
Keep purchases and sales the same here and on Moneybird, in both directions.

This works out what a document on Moneybird has to look like, and what changed on which
side since both were the same. Nothing is sent or fetched here: the connection itself is
not made yet.
"""

from decimal import Decimal

from inventory.models.purchase import PriceVat, PurchaseKinds

MARGIN_TEXT = "Bijzondere regeling: gebruikte goederen"
OWNER_TEXT = "Verkocht voor de eigenaar"


def format_price(amount):
    return f"{Decimal(str(amount)):.2f}"


def format_date(date):
    return date.isoformat() if date else None


def build_purchase_invoice(purchase):
    """
    The purchase invoice that belongs on Moneybird, already from the moment of ordering.

    It has a line for every instrument, because every asset is linked to its own line.
    """
    with_vat = purchase.has_vat and purchase.gets_vat_back
    prices = purchase.divide_over_items(purchase.total)
    items = {item.pk: item for item in purchase.items.all()}
    lines = []
    for pk, price in prices.items():
        item = items[pk]
        lines.append(
            {
                "id": item.moneybird_detail_id,
                "description": " ".join(filter(None, (str(item), item.label))),
                "price": format_price(price),
                "tax": "21%" if with_vat else "",
            }
        )
    return {
        "contact_id": purchase.contact.moneybird_id if purchase.contact else None,
        "reference": purchase.invoice_number,
        "date": format_date(purchase.invoice_date or purchase.ordered_on),
        "currency": purchase.currency,
        "prices_are_incl_tax": with_vat and purchase.price_vat == PriceVat.INCLUDED,
        "is_margin": purchase.kind != PurchaseKinds.VAT,
        "details": lines,
    }


def get_sales_tax(item):
    """The VAT on a sold item, with the text that has to be on the invoice."""
    if item.asset and not item.asset.collection.is_ours:
        return "", OWNER_TEXT
    if item.is_margin:
        return "", MARGIN_TEXT
    return "21%", ""


def build_sales_invoice(sale):
    """
    The sales invoice, on which a trade-in is taken off the total.

    The VAT is always about the full price, so there is no VAT on the trade-in.
    """
    lines = []
    for item in sale.items.all():
        tax, note = get_sales_tax(item)
        lines.append(
            {
                "description": item.description,
                "price": format_price(item.price),
                "tax": tax,
                "note": note,
            }
        )
    trade_in = sale.trade_in.items.all() if sale.trade_in else []
    for item in trade_in:
        if not item.is_cancelled:
            lines.append(
                {
                    "description": f"Inruil: {item}",
                    "price": format_price(-(item.price or 0)),
                    "tax": "",
                    "note": "",
                }
            )
    return {
        "contact_id": sale.contact.moneybird_id if sale.contact else None,
        "date": format_date(sale.sold_on),
        "currency": "EUR",
        "prices_are_incl_tax": True,
        "details": lines,
    }


def summarize(document):
    """The parts of a document that have to be the same on both sides."""
    summary = {
        name: document.get(name) or None for name in ("reference", "date", "currency")
    }
    for line in document.get("details", []):
        if line.get("id"):
            summary[f"price-{line['id']}"] = format_price(line["price"])
    return summary


def compare(agreed, ours, theirs):
    """
    What has to change on which side, given what both sides agreed on the last time.

    What changed on one side goes to the other side. If both sides changed the same
    thing, Moneybird wins, because that is what the accounts are based on.
    """
    to_moneybird, from_moneybird = {}, {}
    for name in sorted({*ours, *theirs}):
        our_value, their_value = ours.get(name), theirs.get(name)
        if our_value == their_value:
            continue
        if agreed and their_value == agreed.get(name):
            to_moneybird[name] = our_value
        else:
            from_moneybird[name] = their_value
    return to_moneybird, from_moneybird


def read_payment(document):
    """
    When a purchase was paid and how many euros that took, or nothing if it is not yet.

    For an invoice in dollars this is what the bank really charged, because the payment
    on Moneybird is linked to the bank statement.
    """
    payments = document.get("payments") or []
    if document.get("state") != "paid" or not payments:
        return None
    return {
        "paid_on": max(payment["payment_date"] for payment in payments),
        "paid_amount": format_price(
            sum(Decimal(str(payment["price_base"])) for payment in payments)
        ),
    }


def take_over(purchase, changes, payment=None):
    """Change a purchase to what it is on Moneybird."""
    fields = {"reference": "invoice_number", "date": "invoice_date"}
    prices = {}
    for name, value in changes.items():
        if name.startswith("price-"):
            prices[int(name.removeprefix("price-"))] = value
        elif name == "reference":
            purchase.invoice_number = value or ""
        elif value is not None:
            setattr(purchase, fields.get(name, name), value)
    if payment:
        purchase.paid_on = payment["paid_on"]
        purchase.paid_amount = payment["paid_amount"]
    if prices:
        shares = purchase.divide_over_items(purchase.total)
        for item in purchase.items.all():
            if item.pk in shares:
                item.price = prices.get(item.moneybird_detail_id, shares[item.pk])
            elif item.is_cancelled:
                item.price = 0
            item.save(update_fields=["price"])
        purchase.extra_costs = 0
    purchase.save()
