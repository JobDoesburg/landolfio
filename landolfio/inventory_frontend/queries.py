"""What we want to know about assets: their status, who has them and what is missing."""

from datetime import date, timedelta

from django.db.models import (
    Case,
    Count,
    Exists,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils.translation import gettext_lazy

from inventory.models.asset import (
    DISPOSAL_BY_STATUS,
    ISSUED_STATES,
    STATES_WITH_LOCATION,
    Asset,
)
from inventory.models.asset_on_document_line import AssetSubscription
from inventory.models.attachment import IMAGE_EXTENSIONS, Attachment
from inventory.models.category import Category, Size
from inventory.models.status_change import StatusChange
from inventory.models.status_type import StatusType

WARNINGS = {
    "status_mismatch": gettext_lazy("Status mismatch"),
    "non_commerce_linked": gettext_lazy("Non-commerce in Moneybird"),
    "missing_sources": gettext_lazy("Missing sources"),
    "no_photos": gettext_lazy("No photos"),
    "new_photos": gettext_lazy("New photos needed"),
    "no_price": gettext_lazy("No price"),
    "no_location": gettext_lazy("No location"),
}

MAX_DAYS_SUBSCRIPTION_STARTS_EARLY = 31

BOW_SUFFIX = "stok"


def with_current_status(queryset):
    """Annotate assets with their current status, its date and its contact."""
    latest = StatusChange.objects.filter(
        asset=OuterRef("pk"), new_status__isnull=False
    ).order_by("-status_date", "-created_at")
    queryset = queryset.annotate(
        latest_status_from_changes=Subquery(latest.values("new_status")[:1]),
        status_since=Subquery(latest.values("status_date")[:1]),
        latest_contact_id=Subquery(latest.values("contact")[:1]),
    )
    return queryset.annotate(
        effective_status=Coalesce("latest_status_from_changes", "local_status")
    )


def with_holder(queryset):
    """
    Annotate assets that are handed out with the customer who has them now.

    That is the customer of the last status change, or else of the subscription on
    Moneybird. Subscriptions often have no end date, so one that started long before the
    asset was handed out is of somebody who had it earlier.
    """
    handed_out_on = Coalesce(OuterRef("status_since"), Value(date(2000, 1, 1)))
    subscriptions = AssetSubscription.objects.filter(
        Q(subscription__end_date=None) | Q(subscription__end_date__gte=date.today()),
        asset=OuterRef("pk"),
        subscription__start_date__gte=handed_out_on
        - timedelta(days=MAX_DAYS_SUBSCRIPTION_STARTS_EARLY),
    ).order_by("-subscription__start_date", "-pk")
    return with_current_status(queryset).annotate(
        holder_id=Case(
            When(
                effective_status__in=ISSUED_STATES,
                then=Coalesce(
                    "latest_contact_id",
                    Subquery(subscriptions.values("subscription__contact")[:1]),
                ),
            )
        )
    )


def get_families():
    """
    The categories, with the bows directly after the instruments they belong to.

    The name of an instrument is also the name of the family, such as cello for the
    categories cello and cellostok.
    """
    families = {}
    for category in Category.objects.all():
        family = category.name_singular.lower().removesuffix(BOW_SUFFIX)
        families.setdefault(family, []).append(category)
    for family, categories in families.items():
        categories.sort(key=lambda category: category.name_singular.lower() != family)
    return families


def count_by_category(assets):
    """
    The categories and sizes of these assets, with how many there are of each.

    Categories of the same family follow each other.
    """
    counts = {}
    for category, size, count in (
        assets.order_by()
        .values("category", "size")
        .annotate(asset_count=Count("pk"))
        .values_list("category", "size", "asset_count")
    ):
        counts.setdefault(category, {})[size] = count
    sizes = list(Size.objects.all())
    return [
        {
            "category": category,
            "family": family,
            "count": sum(counts[category.pk].values()),
            "sizes": [
                {"size": size, "count": counts[category.pk][size.pk]}
                for size in sizes
                if size.pk in counts[category.pk]
            ],
        }
        for family, categories in get_families().items()
        for category in categories
        if category.pk in counts
    ]


def get_photos(**kwargs):
    """The attachments that are images, instead of for example a PDF."""
    condition = Q()
    for extension in IMAGE_EXTENSIONS:
        condition |= Q(attachment__iendswith=extension)
    return Attachment.objects.filter(condition, **kwargs)


def warning_condition(warning):
    """Return the condition for a warning, for assets with their current status."""
    if warning == "status_mismatch":
        is_active = Q(disposal__isnull=True) | Q(disposal="")
        agrees = is_active & ~Q(effective_status__in=list(DISPOSAL_BY_STATUS))
        for status, reason in DISPOSAL_BY_STATUS.items():
            agrees |= Q(effective_status=status, disposal=reason)
        return Q(moneybird_asset_id__isnull=False) & ~agrees
    if warning == "non_commerce_linked":
        return Q(
            collection__commerce=False,
            moneybird_asset_id__isnull=False,
            disposal__isnull=True,
        )
    if warning == "missing_sources":
        return Q(moneybird_asset_id__isnull=False) & (
            Q(moneybird_data__isnull=True)
            | ~Q(moneybird_data__has_key="sources")
            | Q(moneybird_data__sources=[])
            | Q(moneybird_data__sources=None)
        )
    if warning == "no_photos":
        return ~Q(pk__in=get_photos().values("asset"))
    if warning == "new_photos":
        return Q(new_photos_needed_since__isnull=False) & ~Exists(
            get_photos(
                asset=OuterRef("pk"), created_at__gt=OuterRef("new_photos_needed_since")
            )
        )
    if warning == "no_price":
        return Q(listing_price__isnull=True) | Q(listing_price=0)
    if warning == "no_location":
        return Q(location__isnull=True, effective_status__in=STATES_WITH_LOCATION)
    return Q()


def count_warnings():
    """Count how many assets have each of the warnings."""
    archived = StatusType.objects.filter(is_archived=True).values("slug")
    assets = with_current_status(Asset.objects.all())
    active = assets.exclude(effective_status__in=archived)
    counts = []
    for slug, label in WARNINGS.items():
        candidates = assets if slug == "status_mismatch" else active
        count = candidates.filter(warning_condition(slug)).count()
        if count:
            counts.append({"slug": slug, "label": label, "count": count})
    return counts
