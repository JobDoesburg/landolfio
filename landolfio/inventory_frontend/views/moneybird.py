from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.views import View

from inventory.models.asset import Asset, DisposalReasons
from inventory.models.purchase import AssetPeriod
from inventory_frontend.views.mixins import StaffViewMixin


class AssetMoneybirdPanelView(StaffViewMixin, View):
    """Refresh an asset from Moneybird and render its financial details."""

    def post(self, request, pk):
        asset = get_object_or_404(Asset.objects.select_related("collection"), pk=pk)
        was_linked = bool(asset.moneybird_asset_id)
        refreshed = asset.refresh_from_moneybird() is not None
        removed = was_linked and not asset.moneybird_asset_id
        return render(
            request,
            "partials/financial_panel.html",
            {
                "asset": asset,
                "refreshed": refreshed,
                "removed": removed,
                "refresh_failed": was_linked and not refreshed and not removed,
            },
        )


class MoneybirdActionView(StaffViewMixin, View):
    """An action on an asset on Moneybird, after which the user returns to the page."""

    requires_link = True

    def post(self, request, pk):
        asset = get_object_or_404(Asset, pk=pk)
        if self.requires_link and not asset.moneybird_asset_id:
            messages.warning(
                request,
                _("%(name)s is not linked to Moneybird.") % {"name": asset.name},
            )
        elif not self.requires_link and asset.moneybird_asset_id:
            messages.warning(
                request,
                _("%(name)s is already linked to Moneybird.") % {"name": asset.name},
            )
        else:
            self.perform(request, asset)
        return redirect(request.META.get("HTTP_REFERER") or asset.get_absolute_url())

    def perform(self, request, asset):
        raise NotImplementedError


class AssetCreateMoneybirdView(MoneybirdActionView):
    requires_link = False

    def perform(self, request, asset):
        if not asset.start_date or not asset.purchase_value_asset:
            messages.error(
                request,
                _(
                    "Start date and purchase value are required to create a new asset on Moneybird."
                ),
            )
            return
        try:
            asset.create_on_moneybird()
        except Exception as e:
            messages.error(
                request,
                _("Creating %(name)s on Moneybird failed: %(error)s")
                % {"name": asset.name, "error": e},
            )
        else:
            messages.success(
                request, _("%(name)s is created on Moneybird.") % {"name": asset.name}
            )


class AssetLinkMoneybirdView(MoneybirdActionView):
    requires_link = False

    def perform(self, request, asset):
        moneybird_id = request.POST.get("moneybird_asset_id", "").strip()
        if not (moneybird_id.isdecimal() and len(moneybird_id) < 19):
            messages.error(request, _("Enter a valid Moneybird asset ID."))
            return

        linked_asset = Asset.objects.filter(moneybird_asset_id=moneybird_id).first()
        if linked_asset:
            messages.error(
                request,
                _("Moneybird asset %(id)s is already linked to %(name)s.")
                % {"id": moneybird_id, "name": linked_asset.name},
            )
            return
        period = AssetPeriod.objects.filter(moneybird_asset_id=moneybird_id).first()
        if period:
            messages.error(
                request,
                _(
                    "Moneybird asset %(id)s belongs to %(name)s from before it was bought back."
                )
                % {"id": moneybird_id, "name": period.asset.name},
            )
            return

        asset.moneybird_asset_id = int(moneybird_id)
        asset.save(update_fields=["moneybird_asset_id"])
        refreshed = asset.refresh_from_moneybird() is not None
        if not asset.moneybird_asset_id:
            messages.error(
                request,
                _("Moneybird asset %(id)s does not exist.") % {"id": moneybird_id},
            )
        elif refreshed:
            messages.success(
                request, _("%(name)s is linked to Moneybird.") % {"name": asset.name}
            )
        else:
            messages.warning(
                request,
                _(
                    "%(name)s is linked to Moneybird, but its details could not be retrieved yet."
                )
                % {"name": asset.name},
            )


class AssetUnlinkMoneybirdView(MoneybirdActionView):
    def perform(self, request, asset):
        asset.moneybird_asset_id = None
        asset.moneybird_data = None
        asset.save(update_fields=["moneybird_asset_id", "moneybird_data"])
        messages.success(
            request,
            _("%(name)s is no longer linked to Moneybird.") % {"name": asset.name},
        )


class AssetDeleteMoneybirdView(PermissionRequiredMixin, MoneybirdActionView):
    permission_required = "inventory.delete_asset"

    def perform(self, request, asset):
        try:
            asset.delete_from_moneybird()
        except Exception as e:
            messages.error(
                request,
                _("Deleting %(name)s from Moneybird failed: %(error)s")
                % {"name": asset.name, "error": e},
            )
        else:
            messages.success(
                request, _("%(name)s is deleted from Moneybird.") % {"name": asset.name}
            )


class AssetRefreshMoneybirdView(MoneybirdActionView):
    def perform(self, request, asset):
        if asset.refresh_from_moneybird() is not None:
            messages.success(
                request,
                _("The details of %(name)s are refreshed from Moneybird.")
                % {"name": asset.name},
            )
        elif not asset.moneybird_asset_id:
            messages.warning(
                request,
                _(
                    "%(name)s no longer exists on Moneybird, so the connection is removed."
                )
                % {"name": asset.name},
            )
        else:
            messages.error(
                request,
                _("Moneybird could not be reached. These are the last known details."),
            )


class AssetUpdateMoneybirdView(MoneybirdActionView):
    def perform(self, request, asset):
        try:
            asset.update_on_moneybird()
        except Exception as e:
            messages.error(
                request,
                _("Updating %(name)s on Moneybird failed: %(error)s")
                % {"name": asset.name, "error": e},
            )
        else:
            messages.success(
                request, _("%(name)s is updated on Moneybird.") % {"name": asset.name}
            )


class AssetDisposeMoneybirdView(MoneybirdActionView):
    def perform(self, request, asset):
        if asset.is_disposed:
            messages.warning(
                request,
                _("%(name)s is already disposed on Moneybird.") % {"name": asset.name},
            )
            return

        reason = request.POST.get("disposal_reason")
        if reason not in DisposalReasons.values:
            messages.error(request, _("Choose how you want to dispose the asset."))
            return
        try:
            disposal_date = parse_date(request.POST.get("disposal_date", ""))
        except ValueError:
            disposal_date = None
        if disposal_date is None:
            messages.error(request, _("Enter a valid disposal date."))
            return

        try:
            if reason == DisposalReasons.DIVESTED:
                asset.create_divestment_value_change_on_moneybird(disposal_date)
            else:
                asset.fully_depreciate_on_moneybird(disposal_date, "Afgeschreven")
        except Exception as e:
            messages.error(
                request,
                _("Disposing %(name)s on Moneybird failed: %(error)s")
                % {"name": asset.name, "error": e},
            )
        else:
            messages.success(
                request,
                (
                    _("%(name)s is divested on Moneybird.")
                    if reason == DisposalReasons.DIVESTED
                    else _("%(name)s is taken out of use on Moneybird.")
                )
                % {"name": asset.name},
            )
