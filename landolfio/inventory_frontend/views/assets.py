from contextlib import nullcontext
from datetime import date, datetime, time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import ValidationError
from django.http import QueryDict
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import CreateView, DetailView
from django.views.generic.edit import DeleteView, UpdateView
from django_drf_filepond.models import TemporaryUpload

from inventory.heic import HEIC_EXTENSIONS
from inventory.models.asset import (
    ISSUED_STATES,
    STATES_WITH_LOCATION,
    Asset,
    AssetStates,
)
from inventory.models.asset_property import AssetProperty, AssetPropertyValue
from inventory.models.attachment import IMAGE_EXTENSIONS
from inventory.models.location import get_location_tree
from inventory.models.purchase import Purchase
from inventory.models.remarks import Remark
from inventory.services import store_filepond_attachment, sync_disposal_to_moneybird
from inventory_frontend.context_processors import is_customer_mode
from inventory_frontend.filters import (
    parse_decimal,
    warning_condition,
    with_current_status,
)
from inventory_frontend.forms import AssetForm, StatusChangeForm
from inventory_frontend.status_actions import ARCHIVED_STATES, get_quick_actions
from inventory_frontend.templatetags.inventory_tags import get_status_types
from inventory_frontend.views.lists import (
    AssetListView,
    get_asset_filter,
    get_list_url,
)
from inventory_frontend.views.mixins import StaffViewMixin, warn_about_later_status
from inventory_frontend.views.photos import get_photos_to_check, replacing_photos


def get_timeline(asset):
    """Everything that happened with an asset, most recent first."""
    events = []
    for change in asset.status_changes.select_related("contact"):
        events.append(
            {
                "kind": "status",
                "date": change.status_date,
                "created_at": change.created_at,
                "object": change,
            }
        )
    for remark in asset.remarks.all():
        events.append(
            {
                "kind": "remark",
                "date": remark.date or date.min,
                "created_at": None,
                "object": remark,
            }
        )
    for ticket in asset.tickets.select_related("ticket_type", "contact", "assigned_to"):
        events.append(
            {
                "kind": "ticket",
                "date": timezone.localdate(ticket.date_created),
                "created_at": ticket.date_created,
                "object": ticket,
            }
        )
    start_of_day = timezone.make_aware(datetime.combine(date(1970, 1, 1), time.min))
    events.sort(
        key=lambda event: (event["date"], event["created_at"] or start_of_day),
        reverse=True,
    )
    for event in events:
        if event["date"] == date.min:
            event["date"] = None
    return events


def get_upload_labels():
    choose = _("Choose photos or files")
    return {
        "labelIdle": f'<span class="filepond--label-action">{choose}</span> '
        f'{_("or drag them here")}',
        "labelInvalidField": _("Field contains invalid files"),
        "labelFileWaitingForSize": _("Waiting for size"),
        "labelFileSizeNotAvailable": _("Size not available"),
        "labelFileLoading": _("Loading"),
        "labelFileLoadError": _("Error during load"),
        "labelFileProcessing": _("Uploading"),
        "labelFileProcessingComplete": _("Upload complete"),
        "labelFileProcessingAborted": _("Upload cancelled"),
        "labelFileProcessingError": _("Error during upload"),
        "labelFileProcessingRevertError": _("Error during revert"),
        "labelFileRemoveError": _("Error during remove"),
        "labelTapToCancel": _("tap to cancel"),
        "labelTapToRetry": _("tap to retry"),
        "labelTapToUndo": _("tap to undo"),
    }


class AssetDetailView(LoginRequiredMixin, DetailView):
    model = Asset
    context_object_name = "asset"

    def get_template_names(self):
        if is_customer_mode(self.request):
            return ["customer_detail.html"]
        return ["detail.html"]

    def get_queryset(self):
        return with_current_status(super().get_queryset()).select_related(
            "category", "collection", "size"
        )

    def get_list_context(self, asset):
        """The previous and next asset of the list from which this one was opened."""
        querystring = self.request.GET.get("list")
        if querystring is None:
            return {"list_query": None, "back_url": get_list_url()}
        params = QueryDict(querystring, mutable=True)
        params.pop("page", None)
        context = {
            "list_query": params.urlencode(),
            "back_url": get_list_url(params.urlencode()),
        }
        pks = get_asset_filter(self.request, params).pks()
        if asset.pk not in pks:
            return context
        position = pks.index(asset.pk)
        page = position // AssetListView.paginate_by + 1
        if page > 1:
            params["page"] = page
        context["back_url"] = f"{get_list_url(params.urlencode())}#asset-{asset.pk}"
        neighbours = Asset.objects.in_bulk(
            [
                pks[index]
                for index in (position - 1, position + 1)
                if 0 <= index < len(pks)
            ]
        )
        context["list_position"] = position + 1
        context["list_count"] = len(pks)
        if position > 0:
            context["previous_asset"] = neighbours.get(pks[position - 1])
        if position + 1 < len(pks):
            context["next_asset"] = neighbours.get(pks[position + 1])
        return context

    def get_properties(self, asset):
        values = {
            value.property_id: value
            for value in asset.property_values.select_related("property")
        }
        properties = []
        for prop in AssetProperty.objects.filter(categories=asset.category).order_by(
            "order", "name"
        ):
            value = values.get(prop.pk)
            properties.append(
                {
                    "property": prop,
                    "current_value": value.value if value else "",
                    "formatted_value": value.get_formatted_value() if value else "",
                }
            )
        return properties

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        asset = self.object
        asset._status_types_by_slug = get_status_types(self.request)

        locations = get_location_tree()
        for location in locations:
            if location.pk == asset.location_id:
                asset.location = location

        attachments = list(asset.attachments.all())
        context.update(self.get_list_context(asset))
        context["asset_properties"] = self.get_properties(asset)
        context["photos"] = asset.photos
        if is_customer_mode(self.request):
            return context

        context["attachments"] = attachments
        context["locations"] = locations
        context["location_allowed"] = asset.current_status in STATES_WITH_LOCATION
        context["timeline"] = get_timeline(asset)
        context["quick_actions"] = get_quick_actions(asset)
        context["is_handed_out"] = (
            asset.current_status == AssetStates.ISSUED_UNPROCESSED
        )
        context["can_hand_out"] = asset.current_status not in (
            *ISSUED_STATES,
            *ARCHIVED_STATES,
        )
        context["can_buy_back"] = (
            asset.current_status in ARCHIVED_STATES
            and asset.collection.is_ours
            and not Purchase.is_on_trial()
        )
        context["today"] = date.today()
        context["upload_labels"] = get_upload_labels()
        context["scan_tags"] = asset.scantags.all()
        context["photos_to_check"] = get_photos_to_check().filter(pk=asset.pk).first()
        context["needs_new_photos"] = (
            Asset.objects.filter(pk=asset.pk)
            .filter(warning_condition("new_photos"))
            .exists()
        )
        context["needs_photos"] = context["location_allowed"] and (
            context["needs_new_photos"] or not context["photos"]
        )
        if asset.current_status in ISSUED_STATES:
            context["holder"] = next(
                (
                    event["object"].contact
                    for event in context["timeline"]
                    if event["kind"] == "status" and event["object"].new_status
                ),
                None,
            )
        return context

    def post(self, request, *args, **kwargs):
        if is_customer_mode(request):
            return redirect(request.get_full_path())
        asset = self.get_object()
        handlers = {
            "add_remark": self.add_remark,
            "delete_remark": self.delete_remark,
            "create_status_change": self.create_status_change,
            "delete_status_change": self.delete_status_change,
            "update_all": self.update_details,
        }
        handler = handlers.get(request.POST.get("action"), self.upload_attachments)
        handler(request, asset)
        return redirect(request.get_full_path())

    def add_remark(self, request, asset):
        remark = request.POST.get("new_remark", "").strip()
        if remark:
            Remark.objects.create(asset=asset, remark=remark)
            messages.success(request, _("Remark added."))
        else:
            messages.error(request, _("Enter a remark first."))

    def delete_remark(self, request, asset):
        remark_id = request.POST.get("remark_id", "")
        if remark_id.isdecimal():
            asset.remarks.filter(pk=remark_id).delete()
            messages.success(request, _("Remark deleted."))

    def delete_status_change(self, request, asset):
        status_change_id = request.POST.get("status_change_id", "")
        if status_change_id.isdecimal():
            for status_change in asset.status_changes.filter(pk=status_change_id):
                status_change.delete()
            messages.success(request, _("Status change deleted."))

    def create_status_change(self, request, asset):
        form = StatusChangeForm(request.POST, assets=[asset])
        if not form.is_valid():
            for name, errors in form.errors.items():
                label = form.fields[name].label if name in form.fields else ""
                for error in errors:
                    messages.error(request, f"{label}: {error}" if label else error)
            return

        if form.apply(asset):
            messages.success(request, _("Status changed."))
        else:
            warn_about_later_status(request, [asset])

        data = form.cleaned_data
        if (
            data["sync_to_moneybird"]
            and asset.moneybird_asset_id
            and data["new_status"] in (AssetStates.SOLD, AssetStates.AMORTIZED)
        ):
            try:
                sync_disposal_to_moneybird(
                    asset,
                    data["new_status"],
                    data["status_date"],
                    data["comments"].strip(),
                )
                messages.success(request, _("The disposal is processed on Moneybird."))
            except Exception as e:
                messages.error(
                    request,
                    _("Processing this on Moneybird failed: %(error)s") % {"error": e},
                )

    def update_details(self, request, asset):
        data = request.POST
        if "new_location" in data and asset.current_status in STATES_WITH_LOCATION:
            locations = {str(loc.pk): loc for loc in get_location_tree()}
            if data["new_location"] and data["new_location"] not in locations:
                messages.error(request, _("Invalid location selected"))
                return
            asset.location = locations.get(data["new_location"])
            number = data.get("new_location_nr", "").strip()
            if number and not (number.isdecimal() and int(number) <= 32767):
                messages.error(request, _("Invalid location number"))
                return
            asset.location_nr = int(number) if number and asset.location else None

        if "listing_price" in data:
            price = parse_decimal(data["listing_price"])
            if data["listing_price"].strip() and (
                price is None or not 0 <= price < 10**8
            ):
                messages.error(request, _("Invalid listing price"))
                return
            asset.listing_price = price

        asset.save()
        if self.update_properties(request, asset):
            messages.success(request, _("Changes saved."))

    def update_properties(self, request, asset):
        valid = True
        for prop in AssetProperty.objects.filter(categories=asset.category):
            name = f"property_{prop.slug}"
            if name not in request.POST:
                continue
            value = request.POST[name].strip()
            current = AssetPropertyValue.objects.filter(
                asset=asset, property=prop
            ).first()
            if not value:
                if current:
                    current.delete()
                continue
            if current is None:
                current = AssetPropertyValue(asset=asset, property=prop)
            elif current.value == value:
                continue
            current.value = value
            try:
                current.save()
            except ValidationError as e:
                valid = False
                messages.error(request, f"{prop.name}: {' '.join(e.messages)}")
        return valid

    def upload_attachments(self, request, asset):
        stored = 0
        for upload_id in filter(None, request.POST.getlist("filepond")):
            upload = TemporaryUpload.objects.filter(upload_id=upload_id).first()
            if upload is None:
                messages.error(request, _("An upload expired, please try it again."))
                continue
            try:
                is_photo = upload.upload_name.lower().endswith(
                    IMAGE_EXTENSIONS + HEIC_EXTENSIONS
                )
                with replacing_photos(asset) if is_photo else nullcontext():
                    attachment = store_filepond_attachment(asset, upload)
            except FileNotFoundError:
                messages.error(
                    request,
                    _("%(name)s is no longer available, please upload it again.")
                    % {"name": upload.upload_name},
                )
                upload.delete()
                continue
            if attachment is not None:
                stored += 1
        if stored:
            messages.success(
                request,
                ngettext(
                    "%(count)s file uploaded.", "%(count)s files uploaded.", stored
                )
                % {"count": stored},
            )


class AssetCreateView(StaffViewMixin, CreateView):
    template_name = "asset_form.html"
    model = Asset
    form_class = AssetForm

    def get_success_url(self):
        name = "photo_session" if "take_photos" in self.request.POST else "detail"
        return reverse(f"inventory_frontend:{name}", args=[self.object.pk])

    def form_valid(self, form):
        response = super().form_valid(form)
        asset = self.object
        asset.create_status_change(
            new_status=form.cleaned_data["initial_status"],
            status_date=min(asset.start_date or date.today(), date.today()),
            comments=_("Initial status"),
        )

        if (
            settings.AUTO_CREATE_ASSET_ON_MONEYBIRD
            and asset.start_date
            and asset.purchase_value_asset
        ):
            try:
                asset.create_on_moneybird()
                messages.success(
                    self.request,
                    _("%(name)s is created, also on Moneybird.") % {"name": asset.name},
                )
            except Exception as e:
                messages.warning(
                    self.request,
                    _("%(name)s is created, but not on Moneybird: %(error)s")
                    % {"name": asset.name, "error": e},
                )
        else:
            messages.success(
                self.request, _("%(name)s is created.") % {"name": asset.name}
            )
        return response


class AssetUpdateView(StaffViewMixin, UpdateView):
    model = Asset
    form_class = AssetForm
    template_name = "asset_form.html"

    def form_valid(self, form):
        response = super().form_valid(form)
        if self.object.moneybird_asset_id and "name" in form.changed_data:
            try:
                self.object.update_on_moneybird()
            except Exception as e:
                messages.warning(
                    self.request,
                    _("Saved, but updating Moneybird failed: %(error)s") % {"error": e},
                )
                return response
        messages.success(self.request, _("Changes saved."))
        return response

    def get_success_url(self):
        return reverse("inventory_frontend:detail", args=[self.object.pk])


class AssetDeleteView(StaffViewMixin, PermissionRequiredMixin, DeleteView):
    model = Asset
    permission_required = "inventory.delete_asset"
    success_url = reverse_lazy("inventory_frontend:list")
    http_method_names = ["post"]

    def get_success_url(self):
        messages.success(
            self.request, _("%(name)s is deleted.") % {"name": self.object.name}
        )
        return super().get_success_url()
