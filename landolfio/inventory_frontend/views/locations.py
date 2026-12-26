import re
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Max
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import DetailView, TemplateView

from inventory.models.asset import STATES_WITH_LOCATION, Asset
from inventory.models.location import get_location_tree
from inventory.models.location_check import LocationCheck
from inventory.models.status_type import get_status_labels
from inventory.numbers import shorten_registration
from inventory_frontend.filters import with_current_status
from inventory_frontend.templatetags.inventory_tags import get_status_types
from inventory_frontend.views.mixins import StaffViewMixin
from scantags.models import ScanTag

RESUME_CHECK_PERIOD = timedelta(days=1)
MAX_OPEN_ASSETS = 150
MAX_CHECK_ROWS = 50


def get_assets_with_location():
    return with_current_status(Asset.objects.all()).filter(
        location__isnull=False, effective_status__in=STATES_WITH_LOCATION
    )


def get_assets_at(location, locations):
    """The assets that should be at a location or somewhere below it."""
    assets = (
        get_assets_with_location()
        .filter(location__in=location.descendant_ids)
        .select_related("category", "collection", "size")
        .prefetch_related("attachments")
    )
    positions = {loc.pk: index for index, loc in enumerate(locations)}
    by_id = {loc.pk: loc for loc in locations}
    assets = list(assets)
    for asset in assets:
        asset.location = by_id[asset.location_id]
    return sorted(
        assets,
        key=lambda a: (positions[a.location_id], a.location_nr or 99999, a.name),
    )


def get_location(pk):
    locations = get_location_tree()
    for location in locations:
        if location.pk == pk:
            return location, locations
    raise Http404


class LocationListView(StaffViewMixin, TemplateView):
    template_name = "locations.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        locations = get_location_tree()
        counts = dict(
            get_assets_with_location()
            .order_by()
            .values("location")
            .annotate(asset_count=Count("pk"))
            .values_list("location", "asset_count")
        )
        checked = dict(
            LocationCheck.objects.filter(finished_at__isnull=False)
            .order_by()
            .values("location")
            .annotate(last=Max("finished_at"))
            .values_list("location", "last")
        )
        for location in locations:
            location.count = sum(counts.get(pk, 0) for pk in location.descendant_ids)
            location.last_check = checked.get(location.pk)
        context["roots"] = [loc for loc in locations if loc.depth == 0]
        context["without_location"] = (
            with_current_status(Asset.objects.all())
            .filter(location__isnull=True, effective_status__in=STATES_WITH_LOCATION)
            .count()
        )
        return context


class LocationDetailView(StaffViewMixin, TemplateView):
    template_name = "location_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        location, locations = get_location(self.kwargs["pk"])
        assets = get_assets_at(location, locations)
        context["location"] = location
        context["assets"] = assets
        context["show_all"] = len(assets) <= MAX_OPEN_ASSETS
        context["checks"] = LocationCheck.objects.filter(
            location=location
        ).select_related("started_by")[:5]
        return context


class LocationCheckStartView(StaffViewMixin, View):
    def post(self, request, pk):
        location, _locations = get_location(pk)
        check = LocationCheck.objects.filter(
            location=location,
            started_by=request.user,
            finished_at__isnull=True,
            last_scan_at__gte=timezone.now() - RESUME_CHECK_PERIOD,
        ).first()
        if check is None:
            check = LocationCheck.objects.create(
                location=location, started_by=request.user
            )
        return redirect("inventory_frontend:location_check", pk=check.pk)


def find_scanned_asset(code):
    """Find an asset from a scanned tag, the URL on that tag, or a typed name."""
    code = code.strip()
    match = re.search(r"/scan/([^/?#]+)", code)
    if match:
        code = match.group(1)
    tag = (
        ScanTag.objects.filter(pk__iexact=code, asset__isnull=False)
        .select_related("asset")
        .first()
    )
    if tag:
        return tag.asset
    return Asset.objects.filter(name__iexact=shorten_registration(code)).first()


def get_check_result(check, location, locations):
    """The found, missing and unexpected assets of a stock check."""
    by_id = {loc.pk: loc for loc in locations}

    def load(assets):
        assets = list(
            with_current_status(assets)
            .select_related("category", "collection", "size")
            .prefetch_related("attachments")
        )
        for asset in assets:
            if asset.location_id:
                asset.location = by_id[asset.location_id]
        return assets

    scanned = load(check.scanned_assets.all())
    if check.finished_at:
        missing = load(check.missing_assets.all())
        unexpected = load(check.unexpected_assets.all())
        unexpected_pks = {asset.pk for asset in unexpected}
        found = [asset for asset in scanned if asset.pk not in unexpected_pks]
    else:
        expected = get_assets_at(location, locations)
        expected_pks = {asset.pk for asset in expected}
        scanned_pks = {asset.pk for asset in scanned}
        found = [asset for asset in expected if asset.pk in scanned_pks]
        missing = [asset for asset in expected if asset.pk not in scanned_pks]
        unexpected = [asset for asset in scanned if asset.pk not in expected_pks]
    return {"found": found, "missing": missing, "unexpected": unexpected}


class LocationCheckView(StaffViewMixin, DetailView):
    template_name = "location_check.html"
    model = LocationCheck
    context_object_name = "check"

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        if self.object.started_by == request.user and not self.object.finished_at:
            self.object.activate()
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        location, locations = get_location(self.object.location_id)
        result = get_check_result(self.object, location, locations)
        status_types = get_status_types(self.request)
        for assets in result.values():
            for asset in assets:
                asset._status_types_by_slug = status_types
        context.update(result)
        if not self.object.finished_at and "all" not in self.request.GET:
            context["max_rows"] = MAX_CHECK_ROWS
        context["location"] = location
        context["expected_count"] = len(result["found"]) + len(result["missing"])
        context["targets"] = [
            loc for loc in locations if loc.pk in location.descendant_ids
        ]
        return context

    def post(self, request, *args, **kwargs):
        check = get_object_or_404(LocationCheck, pk=kwargs["pk"])
        action = request.POST.get("action")
        scan_result = {}
        if check.finished_at:
            messages.error(request, _("This stock check is already finished."))
        elif action == "finish":
            result = get_check_result(check, *get_location(check.location_id))
            check.finish(result["missing"], result["unexpected"])
            messages.success(request, _("Stock check finished."))
        elif action == "move":
            self.move(request, check)
        elif action == "unscan":
            check.scanned_assets.remove(
                *check.scanned_assets.filter(name=request.POST.get("asset"))
            )
        elif action == "scan":
            code = request.POST.get("code", "")
            asset = find_scanned_asset(code) if code.strip() else None
            if asset:
                check.scan(asset)
                scan_result = {"scanned": asset}
            elif request.htmx:
                scan_result = {"unknown_code": code}
            else:
                messages.error(
                    request, _("No asset found for “%(code)s”.") % {"code": code}
                )
        if request.htmx:
            self.object = check
            context = self.get_context_data(object=check, **scan_result)
            return render(request, "partials/check_content.html", context)
        return redirect(request.get_full_path())

    def move(self, request, check):
        """Register that a scanned asset is in this location from now on."""
        location, locations = get_location(check.location_id)
        targets = {
            str(loc.pk): loc for loc in locations if loc.pk in location.descendant_ids
        }
        target = targets.get(request.POST.get("location"), location)
        asset = check.scanned_assets.filter(name=request.POST.get("asset")).first()
        if asset is None:
            return
        if asset.current_status not in STATES_WITH_LOCATION:
            messages.error(
                request,
                _("%(name)s is “%(status)s”. Change the status first.")
                % {
                    "name": asset.name,
                    "status": get_status_labels()[asset.current_status],
                },
            )
            return
        asset.location = target
        asset.location_nr = None
        asset.save()
        messages.success(
            request,
            _("%(name)s is moved to %(location)s.")
            % {"name": asset.name, "location": target},
        )
