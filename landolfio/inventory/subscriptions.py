"""Which assets a customer rents, by the numbers in the reference of a subscription."""

from collections import defaultdict

from django.db.models import Q
from django.utils import timezone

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


def is_not_ended():
    """The condition for a subscription that runs, or still has to start."""
    today = timezone.localdate()
    return Q(end_date=None) | Q(end_date__gte=today)


def get_not_stopped(assets):
    """The subscriptions for these assets of which nobody entered when they stop."""
    return list(
        Subscription.objects.filter(end_date=None, assets__asset__in=assets)
        .exclude(contact=None)
        .select_related("contact")
        .order_by("-start_date", "-pk")
        .distinct()
    )


def group_by_asset(subscriptions):
    links = AssetSubscription.objects.filter(subscription__in=subscriptions)
    grouped = defaultdict(list)
    for link in links.select_related("subscription__contact"):
        grouped[link.asset_id].append(link.subscription)
    return grouped


def get_rented_by_subscription():
    """The running subscriptions of each asset."""
    today = timezone.localdate()
    return group_by_asset(
        Subscription.objects.filter(is_not_ended(), start_date__lte=today)
    )


def get_upcoming_subscriptions():
    """
    The subscriptions of each asset that still have to start.

    A new renter pays the first period with a separate invoice, so the subscription
    only starts after that.
    """
    today = timezone.localdate()
    return group_by_asset(Subscription.objects.filter(start_date__gt=today))
