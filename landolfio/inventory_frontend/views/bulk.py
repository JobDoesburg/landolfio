import uuid
from decimal import ROUND_HALF_UP, Decimal

import segno
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views import View

from inventory.models.asset import STATES_WITH_LOCATION, Asset
from inventory.models.location import Location
from inventory_frontend.filters import parse_decimal
from inventory_frontend.forms import StatusChangeForm
from inventory_frontend.names import join_names
from inventory_frontend.views.lists import (
    CLEAR_SELECTION_KEY,
    get_list_url,
    parse_asset_ids,
    redirect_back,
)
from inventory_frontend.views.mixins import (
    StaffViewMixin,
    warn_about_later_status,
    warn_about_subscriptions,
)
from scantags.models import ScanTag

MAX_PRICE = Decimal("99999999.99")


def get_selected_assets(request):
    ids = []
    for value in parse_asset_ids(request):
        try:
            ids.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return Asset.objects.filter(pk__in=ids).select_related(
        "category", "size", "collection"
    )


class BulkUpdateView(StaffViewMixin, View):
    """Change the status, location or price of all selected assets."""

    def get(self, request):
        return redirect(get_list_url())

    def post(self, request):
        assets = list(get_selected_assets(request))
        if not assets:
            messages.error(request, _("Select at least one asset."))
            return redirect_back(request)

        handlers = {
            "status": self.update_status,
            "location": self.update_location,
            "price": self.update_price,
        }
        handler = handlers.get(request.POST.get("action"))
        if handler is None:
            messages.error(request, _("Choose what you want to change."))
            return redirect_back(request)

        with transaction.atomic():
            updated = handler(request, assets)
        if updated:
            request.session[CLEAR_SELECTION_KEY] = True
            messages.success(
                request,
                ngettext(
                    "%(count)s asset updated.", "%(count)s assets updated.", updated
                )
                % {"count": updated},
            )
        return redirect_back(request)

    def update_status(self, request, assets):
        form = StatusChangeForm(request.POST, assets=assets)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return None
        outdated = [asset for asset in assets if not form.apply(asset)]
        if outdated:
            warn_about_later_status(request, outdated)
        warn_about_subscriptions(request, form.taken_back)
        if form.cleaned_data["new_status"] in ("sold", "amortized") and any(
            asset.moneybird_asset_id for asset in assets
        ):
            messages.warning(
                request,
                _(
                    "This was not processed on Moneybird. Use the status mismatch "
                    "filter to find the assets that still need to be disposed."
                ),
            )
        return len(assets) - len(outdated)

    def update_location(self, request, assets):
        location_id = request.POST.get("location", "")
        location = None
        if location_id:
            location = (
                Location.objects.filter(pk=location_id).first()
                if location_id.isdecimal()
                else None
            )
            if location is None:
                messages.error(request, _("Invalid location selected"))
                return None

        skipped = []
        for asset in assets:
            if location and asset.current_status not in STATES_WITH_LOCATION:
                skipped.append(asset.name)
                continue
            if asset.location != location:
                asset.location_nr = None
            asset.location = location
            asset.save()
        if skipped:
            messages.warning(
                request,
                _("Skipped because their status does not allow a location: %(names)s")
                % {"names": join_names(skipped)},
            )
        return len(assets) - len(skipped)

    def update_price(self, request, assets):
        amount = parse_decimal(request.POST.get("amount"))
        percentage = request.POST.get("mode") == "percentage"
        if amount is None or (not percentage and not 0 <= amount <= MAX_PRICE):
            messages.error(request, _("Invalid listing price"))
            return None
        if percentage and not -100 < amount <= 1000:
            messages.error(request, _("Invalid percentage"))
            return None

        skipped = []
        for asset in assets:
            if percentage:
                if not asset.listing_price:
                    skipped.append(asset.name)
                    continue
                price = asset.listing_price * (1 + amount / 100)
                asset.listing_price = price.quantize(Decimal(1), ROUND_HALF_UP)
            else:
                asset.listing_price = amount.quantize(Decimal("0.01"), ROUND_HALF_UP)
            asset.save()
        if skipped:
            messages.warning(
                request,
                _("Skipped because they have no price: %(names)s")
                % {"names": join_names(skipped)},
            )
        return len(assets) - len(skipped)


class LabelsView(StaffViewMixin, View):
    """Print labels with the QR code of the scan tag of each selected asset."""

    def get(self, request):
        return redirect(get_list_url())

    def post(self, request):
        assets = list(
            get_selected_assets(request).order_by("name").prefetch_related("scantags")
        )
        if not assets:
            messages.error(request, _("Select at least one asset."))
            return redirect_back(request)

        labels = []
        for asset in assets:
            tag = next(iter(asset.scantags.all()), None)
            if tag is None:
                tag = ScanTag.objects.create(asset=asset)
            url = settings.BASE_URL + reverse("scan", args=[tag.pk])
            labels.append(
                {
                    "asset": asset,
                    "tag": tag,
                    "qr": segno.make(url, error="m", micro=False).svg_data_uri(
                        border=0
                    ),
                }
            )
        return render(request, "labels.html", {"labels": labels})
