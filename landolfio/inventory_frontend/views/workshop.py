from datetime import date

from django.db.models import OuterRef, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views import View
from django.views.generic import TemplateView

from inventory.models.asset import Asset, AssetStates
from inventory.models.location import get_location_tree
from inventory.models.status_change import StatusChange
from inventory.models.status_type import get_status_labels
from inventory.services import change_status
from inventory_frontend.filters import with_current_status
from inventory_frontend.status_actions import MAINTENANCE_STATES
from inventory_frontend.views.mixins import StaffViewMixin, warn_about_later_status


def format_duration(duration):
    """Describe a duration in days, months or years, whichever reads best."""
    days = duration.days
    if days < 60:
        return ngettext("%(count)s day", "%(count)s days", days) % {"count": days}
    if days < 730:
        months = days // 30
        return ngettext("%(count)s month", "%(count)s months", months) % {
            "count": months
        }
    years = days // 365
    return ngettext("%(count)s year", "%(count)s years", years) % {"count": years}


class WorkshopView(StaffViewMixin, TemplateView):
    template_name = "workshop.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        last_comment = (
            StatusChange.objects.filter(asset=OuterRef("pk"))
            .exclude(comments="")
            .order_by("-status_date", "-created_at")
            .values("comments")[:1]
        )
        assets = (
            with_current_status(Asset.objects.all())
            .filter(effective_status__in=MAINTENANCE_STATES)
            .annotate(last_comment=Subquery(last_comment))
            .select_related("category", "size")
            .prefetch_related("attachments")
            .order_by("status_since", "name")
        )
        locations = {location.pk: location for location in get_location_tree()}
        columns = {state.value: [] for state in MAINTENANCE_STATES}
        for asset in assets:
            if asset.location_id:
                asset.location = locations[asset.location_id]
            if asset.status_since:
                asset.duration = format_duration(date.today() - asset.status_since)
            columns[asset.effective_status].append(asset)
        context["columns"] = [
            {"status": status, "assets": assets} for status, assets in columns.items()
        ]
        labels = get_status_labels()
        context["targets"] = [
            {"value": status, "label": labels[status]}
            for status in (*MAINTENANCE_STATES, AssetStates.AVAILABLE)
        ]
        return context


class WorkshopMoveView(StaffViewMixin, View):
    """Move an asset to another column of the workshop board."""

    def post(self, request):
        asset = get_object_or_404(Asset, name=request.POST.get("asset"))
        status = request.POST.get("status")
        if status not in (*MAINTENANCE_STATES, AssetStates.AVAILABLE):
            return JsonResponse({"error": _("Invalid status")}, status=400)
        if status != asset.current_status:
            change_status(asset, status, date.today())
            if status != asset.current_status:
                warn_about_later_status(request, [asset])
        return redirect("inventory_frontend:workshop")
