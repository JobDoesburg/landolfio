"""Which assets a customer rents, by the numbers in the reference of a subscription."""

from accounting.models import Subscription
from inventory.models.asset_on_document_line import AssetSubscription
from inventory.numbers import get_asset_numbers, match_numbers


def link_subscription(subscription, numbers=None):
    """
    Link a subscription to the assets in its reference, such as "C123, CS45".

    Links with a value were not made here, so those are never removed.
    """
    numbers = get_asset_numbers() if numbers is None else numbers
    pks = set(match_numbers(subscription.reference, numbers)[0])
    links = AssetSubscription.objects.filter(subscription=subscription)
    links.filter(value=None).exclude(asset__in=pks).delete()
    AssetSubscription.objects.bulk_create(
        [AssetSubscription(asset_id=pk, subscription=subscription) for pk in pks],
        ignore_conflicts=True,
    )


def link_subscriptions():
    numbers = get_asset_numbers()
    for subscription in Subscription.objects.all():
        link_subscription(subscription, numbers)
