"""What the invoices of purchases and sales have to look like on Moneybird."""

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
