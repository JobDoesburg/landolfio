"""What a sale means for the assets."""

from django.db import transaction

from inventory.models.asset import AssetStates
from inventory.services import change_status, get_date_that_counts


def process_sale(sale):
    """
    Mark everything that was sold as sold. Practice does not change anything.

    Somebody may have changed the status between the sale and filling it in here.
    """
    if sale.is_trial:
        return
    with transaction.atomic():
        for item in sale.items.select_related("asset"):
            if item.asset:
                change_status(
                    item.asset,
                    AssetStates.SOLD,
                    get_date_that_counts(item.asset, sale.sold_on),
                    comments=str(sale.customer),
                    contact=sale.contact,
                )
