from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import ListView

from inventory.models.asset import Asset
from inventory.selling import process_sale
from inventory_frontend.filters import parse_decimal
from inventory_frontend.forms import PurchaseLineForm, SaleForm, SaleLineForm
from inventory_frontend.purchases import delete_purchase
from inventory_frontend.sales import (
    describe_sale,
    find_assets_in_sale,
    get_sales,
    save_items,
    save_trade_in,
    search_sales,
)
from inventory_frontend.status_actions import ARCHIVED_STATES
from inventory_frontend.views.lists import EndlessListMixin
from inventory_frontend.views.mixins import StaffViewMixin
from inventory_frontend.views.orders import PickedAssetsMixin, get_line_context


class SaleListView(EndlessListMixin, StaffViewMixin, ListView):
    context_object_name = "sales"

    def get_template_names(self):
        return ["partials/sale_items.html" if self.list_part else "sales.html"]

    @property
    def query(self):
        return self.request.GET.get("q", "").strip()

    @property
    def is_finished(self):
        return self.request.GET.get("state") == "finished"

    def get_queryset(self):
        if self.query:
            return search_sales(get_sales(), self.query)
        return get_sales().filter(finished_on__isnull=not self.is_finished)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for sale in context["sales"]:
            describe_sale(sale)
        context["query"] = self.query
        context["state"] = "finished" if self.is_finished else "open"
        context["states"] = [
            {
                "name": "open",
                "label": _("To be completed"),
                "icon": "fa-list-check",
                "count": get_sales().filter(finished_on__isnull=True).count(),
            },
            {
                "name": "finished",
                "label": _("Finished"),
                "icon": "fa-circle-check",
                "count": get_sales().filter(finished_on__isnull=False).count(),
            },
        ]
        return context


class SaleFormView(PickedAssetsMixin, StaffViewMixin, View):
    """Fill in what a customer buys, and what they trade in for it."""

    sale = None

    def check_picked(self, picked, unknown):
        errors = super().check_picked(picked, unknown)
        without_price = [asset.name for asset, price in picked.items() if not price]
        if without_price:
            errors.append(
                _("Fill in the price of %(names)s.")
                % {"names": ", ".join(without_price)}
            )
        archived = [a.name for a in picked if a.current_status in ARCHIVED_STATES]
        if archived:
            errors.append(
                _("This was already sold or amortized: %(names)s")
                % {"names": ", ".join(archived)}
            )
        already = find_assets_in_sale(list(picked), self.sale)
        if already:
            errors.append(
                _("This is already part of a sale: %(names)s")
                % {"names": ", ".join(asset.name for asset in already)}
            )
        return errors

    def check_trade_in(self, lines):
        if any(
            line.is_valid() and line.cleaned_data["price"] is None for line in lines
        ):
            return [_("Fill in what the customer gets for the trade-in.")]
        return []

    def post(self, request, *args, **kwargs):
        form = SaleForm(request.POST, instance=self.sale)
        extras = SaleLineForm.from_rows(request.POST)
        lines = PurchaseLineForm.from_rows(request.POST, PurchaseLineForm.get_choices())
        picked, unknown = self.get_picked()
        errors = self.check_picked(picked, unknown) + self.check_trade_in(lines)
        valid = all(f.is_valid() for f in (form, *extras, *lines))
        if valid and not errors and not (picked or extras):
            errors.append(_("Fill in what is sold."))
        if not valid or errors:
            return self.show(form, picked, extras, lines, errors)

        with transaction.atomic():
            sale = form.save(commit=False)
            is_new = sale.pk is None
            if is_new:
                sale.created_by = request.user
                sale.is_trial = sale.is_on_trial()
            sale.save()
            assets = [(asset, parse_decimal(price)) for asset, price in picked.items()]
            save_items(sale, assets, extras)
            save_trade_in(sale, lines)
            if is_new:
                process_sale(sale)
        messages.success(request, _("The sale is saved."))
        return redirect(sale)

    def show(self, form, picked, extras, lines, errors=()):
        return render(
            self.request,
            "sale_form.html",
            get_line_context(lines)
            | {
                "form": form,
                "sale": self.sale,
                "extras": extras,
                "empty_extra": SaleLineForm(),
                "picked": [
                    {"asset": asset, "price": price} for asset, price in picked.items()
                ],
                "errors": errors,
            },
        )


def format_price(price):
    return "" if price is None else f"{price:.2f}"


class SaleCreateView(SaleFormView):
    def get(self, request):
        assets = Asset.objects.filter(
            name__in=request.GET.getlist("asset")
        ).select_related("category", "size")
        picked = {asset: format_price(asset.listing_price) for asset in assets}
        return self.show(SaleForm(), picked, [], [])


class SaleUpdateView(SaleFormView):
    """Only for practice: what is really sold cannot be changed afterwards."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.sale = get_object_or_404(get_sales(), pk=kwargs["pk"], is_trial=True)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, pk):
        items = list(self.sale.items.select_related("asset__category", "asset__size"))
        picked = {i.asset: format_price(i.price) for i in items if i.asset}
        extras = [
            SaleLineForm(
                initial={
                    "extra_description": item.description,
                    "extra_price": format_price(item.price),
                }
            )
            for item in items
            if not item.asset
        ]
        return self.show(SaleForm(instance=self.sale), picked, extras, [])


class SaleDetailView(StaffViewMixin, View):
    def get(self, request, pk):
        return render(
            request, "sale_detail.html", {"sale": describe_sale(self.get_sale())}
        )

    def post(self, request, pk):
        handlers = {
            "paid": self.mark_paid,
            "finish": self.finish,
            "reopen": self.reopen,
            "delete": self.delete,
        }
        handler = handlers.get(request.POST.get("action"))
        if handler is None:
            raise Http404
        sale = self.get_sale()
        return handler(request, sale) or redirect(sale)

    def get_sale(self):
        return get_object_or_404(get_sales(), pk=self.kwargs["pk"])

    def mark_paid(self, request, sale):
        sale.paid_on = timezone.localdate()
        sale.save(update_fields=["paid_on"])

    def finish(self, request, sale):
        sale.finished_on = timezone.localdate()
        sale.save(update_fields=["finished_on"])
        messages.success(request, _("The sale is finished."))
        return redirect("inventory_frontend:sales")

    def reopen(self, request, sale):
        sale.finished_on = None
        sale.save(update_fields=["finished_on"])

    def delete(self, request, sale):
        if not sale.is_trial:
            raise Http404
        trade_in = sale.trade_in
        with transaction.atomic():
            sale.delete()
            if trade_in and trade_in.is_trial:
                delete_purchase(trade_in)
        messages.success(request, _("The sale is deleted."))
        return redirect("inventory_frontend:sales")
