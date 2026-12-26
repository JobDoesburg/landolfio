from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import ListView, TemplateView

from inventory.models.asset import Asset
from inventory.models.purchase import PurchaseKinds
from inventory_frontend.documents import store_document
from inventory_frontend.filters import parse_decimal
from inventory_frontend.forms import PurchaseForm, PurchaseLineForm
from inventory_frontend.purchases import (
    add_items,
    count_open_purchases,
    describe_purchase,
    find_assets_in_purchase,
    get_awaited_assets,
    get_open_purchases,
    get_previous_owner,
    get_purchases,
    search_purchases,
)
from inventory_frontend.status_actions import ARCHIVED_STATES
from inventory_frontend.views.lists import EndlessListMixin
from inventory_frontend.views.mixins import StaffViewMixin
from inventory_frontend.views.orders import PickedAssetsMixin, get_line_context


class PurchaseListView(EndlessListMixin, StaffViewMixin, ListView):
    context_object_name = "purchases"

    def get_template_names(self):
        return ["partials/purchase_items.html" if self.list_part else "purchases.html"]

    @property
    def query(self):
        return self.request.GET.get("q", "").strip()

    @property
    def state(self):
        state = self.request.GET.get("state")
        return state if state in ("booking", "finished") else "underway"

    def get_queryset(self):
        if self.query:
            return search_purchases(get_purchases(), self.query)
        if self.state == "finished":
            return get_purchases().filter(finished_on__isnull=False)
        on_the_way, to_book = get_open_purchases()
        return to_book if self.state == "booking" else on_the_way

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for purchase in context["purchases"]:
            describe_purchase(purchase)
        counts = count_open_purchases()
        context["query"] = self.query
        context["state"] = self.state
        context["states"] = [
            {
                "name": "underway",
                "label": _("On the way"),
                "icon": "fa-truck",
                "count": counts["on_the_way"],
            },
            {
                "name": "booking",
                "label": _("Delivered, to be booked"),
                "icon": "fa-file-invoice",
                "count": counts["to_book"],
            },
            {
                "name": "finished",
                "label": _("Finished"),
                "icon": "fa-circle-check",
                "count": get_purchases().filter(finished_on__isnull=False).count(),
            },
        ]
        if self.state == "underway" and not self.query:
            context["awaited_assets"] = get_awaited_assets()
        return context


class DeliveryView(StaffViewMixin, TemplateView):
    """Something is delivered: find the purchase that it belongs to, if there is one."""

    template_name = "delivery.html"

    def get_context_data(self, **kwargs):
        on_the_way, _to_book = get_open_purchases()
        return super().get_context_data(
            purchases=[describe_purchase(purchase) for purchase in on_the_way], **kwargs
        )


class PurchaseFormView(PickedAssetsMixin, StaffViewMixin, View):
    """Fill in what was ordered: a line for every kind of instrument."""

    purchase = None

    @property
    def is_unordered(self):
        return self.purchase is None and "delivered" in self.request.GET

    def check_picked(self, picked, unknown):
        errors = super().check_picked(picked, unknown)
        already = find_assets_in_purchase(list(picked), self.purchase)
        if already:
            errors.append(
                _("This is already part of a purchase: %(names)s")
                % {"names": ", ".join(asset.name for asset in already)}
            )
        return errors

    def post(self, request, *args, **kwargs):
        form = PurchaseForm(
            request.POST, instance=self.purchase, is_unordered=self.is_unordered
        )
        lines = PurchaseLineForm.from_rows(request.POST, PurchaseLineForm.get_choices())
        picked, unknown = self.get_picked()
        errors = self.check_picked(picked, unknown)
        valid = all([form.is_valid(), *(line.is_valid() for line in lines)])
        if valid and not errors and not (lines or picked or self.purchase):
            errors.append(_("Fill in at least one instrument."))
        if not valid or errors:
            return self.show(form, lines, picked, errors)

        with transaction.atomic():
            purchase = form.save(commit=False)
            if purchase.pk is None:
                purchase.created_by = request.user
                purchase.is_trial = purchase.is_on_trial()
            purchase.save()
            add_items(
                purchase,
                lines,
                [(asset, parse_decimal(price)) for asset, price in picked.items()],
            )
        store_documents(request, purchase)
        messages.success(request, _("The purchase is saved."))
        url = purchase.get_absolute_url()
        return redirect(f"{url}#receive" if self.is_unordered else url)

    def show(self, form, lines, picked, errors=()):
        return render(
            self.request,
            "purchase_form.html",
            get_line_context(lines)
            | {
                "form": form,
                "purchase": self.purchase,
                "is_unordered": self.is_unordered,
                "picked": [
                    {"asset": asset, "price": price} for asset, price in picked.items()
                ],
                "errors": errors,
            },
        )


class PurchaseCreateView(PurchaseFormView):
    def get(self, request):
        names = request.GET.getlist("asset")
        assets = list(
            Asset.objects.filter(name__in=names)
            .select_related("category", "size")
            .order_by("name")
        )
        initial = {}
        if assets and assets[0].collection.is_ours:
            initial["collection"] = assets[0].collection_id
        if len(assets) == 1 and assets[0].current_status in ARCHIVED_STATES:
            initial["kind"] = PurchaseKinds.PRIVATE
            owner = get_previous_owner(assets[0])
            if owner:
                initial["supplier"] = str(owner)
                initial["contact_id"] = owner.pk
        form = PurchaseForm(initial=initial, is_unordered=self.is_unordered)
        return self.show(form, [] if assets else None, dict.fromkeys(assets, ""))


class PurchaseUpdateView(PurchaseFormView):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.purchase = get_object_or_404(get_purchases(), pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, pk):
        return self.show(PurchaseForm(instance=self.purchase), [], {})


def store_documents(request, purchase):
    """Add the uploaded files, and tell which of them are not a document."""
    stored = 0
    for file in request.FILES.getlist("files"):
        try:
            store_document(purchase, file)
            stored += 1
        except ValueError:
            messages.error(
                request,
                _("%(name)s cannot be added. Choose a PDF or a photo.")
                % {"name": file.name},
            )
    return stored
