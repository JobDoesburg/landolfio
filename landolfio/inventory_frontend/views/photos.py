from datetime import date, timedelta

from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.generic import DetailView, TemplateView
from django_htmx.http import HttpResponseLocation

from inventory.models.asset import ISSUED_STATES, Asset
from inventory.models.status_change import StatusChange
from inventory.services import store_photo
from inventory_frontend.filters import get_photos, warning_condition
from inventory_frontend.views.in_house import get_assets_in_house
from inventory_frontend.views.locations import find_scanned_asset
from inventory_frontend.views.mixins import StaffViewMixin, is_partial

RETURNED_PERIOD = timedelta(days=30)
MAX_ASSETS = 24


def get_returned_assets():
    """Assets that were returned recently, without a photo since then."""
    changes = StatusChange.objects.filter(asset=OuterRef("pk"))
    issued = changes.filter(new_status__in=ISSUED_STATES).order_by(
        "-status_date", "-created_at"
    )
    returned = (
        changes.filter(new_status__isnull=False)
        .exclude(new_status__in=ISSUED_STATES)
        .filter(
            Q(status_date__gt=OuterRef("issued_on"))
            | Q(
                status_date=OuterRef("issued_on"),
                created_at__gt=OuterRef("issued_at"),
            )
        )
        .order_by("status_date", "created_at")
    )
    return (
        get_assets_in_house()
        .annotate(
            issued_on=Subquery(issued.values("status_date")[:1]),
            issued_at=Subquery(issued.values("created_at")[:1]),
        )
        .annotate(returned_on=Subquery(returned.values("status_date")[:1]))
        .filter(returned_on__gte=date.today() - RETURNED_PERIOD)
        .exclude(
            Exists(
                get_photos(
                    asset=OuterRef("pk"), upload_date__gte=OuterRef("returned_on")
                )
            )
        )
        .order_by("-returned_on", "name")
    )


def get_new_assets_without_photos():
    return (
        get_assets_in_house()
        .filter(warning_condition("no_photos"))
        .order_by(F("created_at").desc(), "name")
    )


class PhotoPickerView(StaffViewMixin, TemplateView):
    """Choose the asset to photograph, by scanning its tag or from what is to be done."""

    def get_template_names(self):
        if is_partial(self.request):
            return ["partials/photo_picker.html"]
        return ["photos.html"]

    def get(self, request, *args, **kwargs):
        code = request.GET.get("code", "").strip()
        if code:
            asset = find_scanned_asset(code)
            if asset:
                url = reverse("inventory_frontend:photo_session", args=[asset.pk])
                if is_partial(request):
                    return HttpResponseLocation(url, target="#photo-content")
                return redirect(url)
            kwargs["unknown_code"] = code.rstrip("/").rsplit("/", 1)[-1]
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        returned = list(
            get_returned_assets()
            .select_related("category", "size")
            .prefetch_related("attachments")
        )
        without_photos = get_new_assets_without_photos().exclude(
            pk__in=[asset.pk for asset in returned]
        )
        context["returned"] = returned[:MAX_ASSETS]
        context["more_returned"] = returned[MAX_ASSETS:]
        context["returned_count"] = len(returned)
        context["without_photos_count"] = without_photos.count()
        context["without_photos"] = without_photos.select_related(
            "category", "size"
        ).prefetch_related("attachments")[:MAX_ASSETS]
        return context


class PhotoSessionView(StaffViewMixin, DetailView):
    """Take or choose photos of one asset."""

    model = Asset
    context_object_name = "asset"

    def get_template_names(self):
        if is_partial(self.request):
            return ["partials/photo_session.html"]
        return ["photos.html"]

    def post(self, request, *args, **kwargs):
        asset = self.get_object()
        try:
            photo = store_photo(asset, request.FILES.get("photo"))
        except ValueError:
            return JsonResponse({"error": _("This file is not a photo.")}, status=400)
        delete_url = reverse(
            "inventory_frontend:attachment_delete", args=[asset.pk, photo.pk]
        )
        return JsonResponse({"delete_url": f"{delete_url}?quiet=1"}, status=201)
