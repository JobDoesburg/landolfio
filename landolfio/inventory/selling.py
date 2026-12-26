"""What a sale means for the assets."""

from django.db import transaction

from inventory.models.asset import AssetStates
from inventory.services import change_status


def process_sale(sale):
    """Mark everything that was sold as sold. Practice does not change anything."""
    if sale.is_trial:
        return
    with transaction.atomic():
        for item in sale.items.select_related("asset"):
            if item.asset:
                change_status(
                    item.asset,
                    AssetStates.SOLD,
                    sale.sold_on,
                    comments=str(sale.customer),
                    contact=sale.contact,
                )
