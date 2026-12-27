from datetime import date, timedelta

from django.db.models import Count, F
from django.shortcuts import redirect
from django.views.generic import TemplateView

from inventory.models.asset import STATES_WITH_LOCATION, Asset
from inventory.models.collection import Collection
from inventory.models.location import get_location_tree
from inventory.models.purchase import Purchase
from inventory.models.status_change import StatusChange
from inventory.models.status_type import StatusType, get_status_tree
from inventory_frontend.models import SavedView
from inventory_frontend.purchases import count_open_purchases
from inventory_frontend.queries import (
    count_by_category,
    count_warnings,
    with_current_status,
)
from inventory_frontend.rentals import get_handed_out_assets, get_open_renters
from inventory_frontend.views.locations import get_assets_with_location
from inventory_frontend.views.tickets import get_open_tickets
from inventory_frontend.views.mixins import StaffViewMixin
from inventory_frontend.views.photos import (
    get_new_assets_without_photos,
    get_assets_needing_new_photos,
    get_photos_to_check,
)

RECENT_ASSET_COUNT = 10
NEW_ASSET_PERIOD = timedelta(minutes=5)


def count_items(items, keys, counts):
    """The items that have assets, with the total of the counts of all their keys."""
    counted = [
        {"item": item, "count": sum(counts.get(key, 0) for key in getattr(item, keys))}
        for item in items
    ]
    return [item for item in counted if item["count"]]


def count_groups(items, children, keys, counts):
    """Count the assets of every item, and also those of the items right below it."""
    groups = count_items(items, keys, counts)
    for group in groups:
        group["children"] = count_items(getattr(group["item"], children), keys, counts)
    return groups


def get_recent_assets():
    """The assets that were last created or changed, with what happened to them."""
    changes = {}
    for change in (
        StatusChange.objects.select_related("contact")
        .order_by("-created_at")
        .iterator(chunk_size=100)
    ):
        changes.setdefault(change.asset_id, change)
        if len(changes) == RECENT_ASSET_COUNT:
            break
    assets = {
        asset.pk: asset
        for pks in (
            list(changes),
            Asset.objects.order_by("-updated_at").values("pk")[:RECENT_ASSET_COUNT],
        )
        for asset in with_current_status(Asset.objects.filter(pk__in=pks))
        .select_related("category", "collection", "size")
        .prefetch_related("attachments")
        .defer("moneybird_data", "raw_data")
    }
    recent = []
    for asset in assets.values():
        change = changes.get(asset.pk)
        item = {"asset": asset, "kind": "changed", "changed_at": asset.updated_at}
        if change and change.created_at >= asset.updated_at - timedelta(seconds=5):
            item["changed_at"] = max(change.created_at, asset.updated_at)
            item["contact"] = change.contact
            item["comments"] = change.comments
            if change.new_status:
                item["kind"] = "status"
                item["status"] = change.new_status
        if item["changed_at"] - asset.created_at < NEW_ASSET_PERIOD:
            item["kind"] = "created"
        recent.append(item)
    recent.sort(key=lambda item: item["changed_at"], reverse=True)
    return recent[:RECENT_ASSET_COUNT]


class PublicIndexView(TemplateView):
    template_name = "public_index.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("inventory_frontend:dashboard")
        return super().dispatch(request, *args, **kwargs)


class DashboardView(StaffViewMixin, TemplateView):
    template_name = "dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        status_types = list(StatusType.objects.all())
        archived = [s.slug for s in status_types if s.is_archived]
        assets = with_current_status(Asset.objects.all()).order_by()
        active = assets.exclude(effective_status__in=archived)

        status_counts = dict(
            assets.values("effective_status")
            .annotate(asset_count=Count("pk"))
            .values_list("effective_status", "asset_count")
        )
        context["statuses"] = count_groups(
            [item for item in get_status_tree(status_types) if not item.is_archived],
            "children",
            "slugs",
            status_counts,
        )
        context["active_count"] = sum(s["count"] for s in context["statuses"])
        context["in_house_count"] = sum(
            status_counts.get(status, 0) for status in STATES_WITH_LOCATION
        )

        context["categories"] = count_by_category(active)

        location_counts = dict(
            get_assets_with_location()
            .order_by()
            .values("location")
            .annotate(asset_count=Count("pk"))
            .values_list("location", "asset_count")
        )
        context["locations"] = count_groups(
            [location for location in get_location_tree() if location.depth == 0],
            "child_locations",
            "descendant_ids",
            location_counts,
        )

        collection_counts = dict(
            active.values("collection")
            .annotate(asset_count=Count("pk"))
            .values_list("collection", "asset_count")
        )
        context["collections"] = [
            {"collection": collection, "count": collection_counts[collection.pk]}
            for collection in Collection.objects.all()
            if collection.pk in collection_counts
        ]

        tickets = get_open_tickets()
        context["ticket_count"] = tickets.count()
        context["tickets"] = (
            tickets.select_related("ticket_type", "contact", "assigned_to")
            .prefetch_related("assets")
            .order_by(F("date_due").asc(nulls_last=True), "date_created")[:8]
        )
        context["today"] = date.today()
        context["warnings"] = [
            warning
            for warning in count_warnings()
            if warning["slug"] not in ("no_photos", "new_photos")
        ]
        context["renter_count"] = get_open_renters().count()
        context["handed_out_count"] = get_handed_out_assets().count()
        if not Purchase.is_on_trial():
            context["purchase_counts"] = count_open_purchases()
        context["photo_check_count"] = get_photos_to_check().count()
        context["photo_count"] = (
            get_assets_needing_new_photos().count()
            + get_new_assets_without_photos().count()
        )
        context["recent_assets"] = get_recent_assets()
        context["saved_views"] = SavedView.objects.all()
        return context
