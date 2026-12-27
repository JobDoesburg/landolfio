from contextlib import contextmanager, nullcontext

from django.contrib import messages
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View
from django.views.generic import DetailView, TemplateView
from django_htmx.http import HttpResponseLocation

from inventory.models.asset import ISSUED_STATES, Asset
from inventory.models.attachment import Attachment
from inventory.models.status_change import StatusChange
from inventory.services import add_attachment, review_photos, store_file
from inventory_frontend.filters import get_photos, warning_condition
from inventory_frontend.forms import UploadForm
from inventory_frontend.views.in_house import get_assets_in_house
from inventory_frontend.views.lists import redirect_back
from inventory_frontend.views.locations import find_scanned_asset
from inventory_frontend.views.mixins import StaffViewMixin, is_partial

MAX_ASSETS = 24
MAX_CHECKS = 6
PHOTOS_PER_CHECK = 3


def get_photos_to_check():
    """Returned assets of which nobody has said yet whether the photos are still good."""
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
        .filter(
            Q(photos_checked_on__isnull=True)
            | Q(photos_checked_on__lt=F("returned_on")),
            ~warning_condition("new_photos"),
            Exists(get_photos(asset=OuterRef("pk"))),
            ~Exists(
                get_photos(
                    asset=OuterRef("pk"), upload_date__gte=OuterRef("returned_on")
                )
            ),
            returned_on__isnull=False,
        )
        .order_by("-returned_on", "name")
    )


def get_assets_needing_new_photos():
    return (
        get_assets_in_house()
        .filter(warning_condition("new_photos"))
        .order_by("-new_photos_needed_since", "name")
    )


def get_new_assets_without_photos():
    return (
        get_assets_in_house()
        .filter(warning_condition("no_photos"), new_photos_needed_since__isnull=True)
        .order_by(F("created_at").desc(), "name")
    )


def load_photos(assets):
    """The assets with their photos, and when the newest of these was added."""
    assets = list(
        assets.select_related("category", "size").prefetch_related("attachments")
    )
    for asset in assets:
        photos = asset.photos
        asset.first_photos = photos[:PHOTOS_PER_CHECK]
        asset.other_photos = photos[PHOTOS_PER_CHECK:]
        asset.newest_photo_on = max((p.upload_date for p in photos), default=None)
    return assets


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
        to_check = load_photos(get_photos_to_check())
        needing_photos = load_photos(get_assets_needing_new_photos())
        without_photos = get_new_assets_without_photos()
        context["to_check"] = to_check[:MAX_CHECKS]
        context["more_to_check"] = to_check[MAX_CHECKS:]
        context["to_check_count"] = len(to_check)
        context["needing_photos"] = needing_photos[:MAX_ASSETS]
        context["more_needing_photos"] = needing_photos[MAX_ASSETS:]
        context["needing_photos_count"] = len(needing_photos)
        context["without_photos_count"] = without_photos.count()
        context["without_photos"] = without_photos.select_related(
            "category", "size"
        ).prefetch_related("attachments")[:MAX_ASSETS]
        return context


@contextmanager
def replacing_photos(asset):
    """Let the photos that are added replace the ones that still had to be checked."""
    with transaction.atomic():
        Asset.objects.select_for_update().get(pk=asset.pk)
        if get_photos_to_check().filter(pk=asset.pk).exists():
            review_photos(asset, "new")
        yield


class PhotoReviewView(StaffViewMixin, View):
    """Record whether the photos of an asset are still good."""

    confirmations = {
        "good": gettext_lazy("Saved: the photos are still good."),
        "new": gettext_lazy("Saved: this instrument needs new photos."),
        "not_needed": gettext_lazy("Saved: no new photos are needed."),
    }

    def post(self, request, pk):
        asset = get_object_or_404(Asset, pk=pk)
        decision = request.POST.get("decision")
        if decision in ("good", "new", "not_needed", "undo"):
            review_photos(asset, decision)
        if not is_partial(request):
            if decision in self.confirmations:
                messages.success(request, self.confirmations[decision])
            return redirect_back(
                request, reverse("inventory_frontend:detail", args=[asset.pk])
            )
        to_check = get_photos_to_check()
        asset = next(iter(load_photos(to_check.filter(pk=pk))), asset)
        context = {
            "asset": asset,
            "decision": decision,
            "to_check_count": to_check.count(),
        }
        return render(request, "partials/photo_check.html", context)


class PhotoSessionView(StaffViewMixin, DetailView):
    """Take or choose photos of one asset."""

    model = Asset
    context_object_name = "asset"

    def get_template_names(self):
        if is_partial(self.request):
            return ["partials/photo_session.html"]
        return ["photos.html"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["to_check"] = get_photos_to_check().filter(pk=self.object.pk).exists()
        return context


class AttachmentUploadView(StaffViewMixin, View):
    """Add a photo or another file to an asset, only once if it is sent again."""

    def post(self, request, asset_pk):
        asset = Asset.objects.filter(pk=asset_pk).first()
        if asset is None:
            error = _("This instrument does not exist anymore.")
            return JsonResponse({"error": error}, status=404)
        form = UploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return JsonResponse({"error": _("This file is empty.")}, status=400)
        upload_id = form.cleaned_data["upload_id"]
        attachment = Attachment.objects.filter(upload_id=upload_id).first()
        if attachment is None:
            try:
                attachment = store_file(asset, form.cleaned_data["file"], upload_id)
            except ValueError:
                error = _("This photo cannot be read.")
                return JsonResponse({"error": error}, status=400)
            with replacing_photos(asset) if attachment.is_image else nullcontext():
                attachment = add_attachment(attachment)
        delete_url = reverse(
            "inventory_frontend:attachment_delete",
            args=[attachment.asset_id, attachment.pk],
        )
        return JsonResponse({"delete_url": f"{delete_url}?quiet=1"}, status=201)
