import mimetypes

from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views import View

from inventory.models.asset import AssetStates
from inventory.models.location import get_location_tree
from inventory.models.purchase import PriceVat, Purchase, PurchaseDocument
from inventory.moneybird_invoices import build_purchase_invoice
from inventory.purchasing import update_purchase_values
from inventory_frontend.deliveries import (
    ReceiveError,
    add_suggestions,
    read_received,
    receive_items,
    save_draft,
)
from inventory_frontend.forms import (
    DeliveredItemForm,
    PurchaseInvoiceForm,
    PurchaseLineForm,
    StatusChangeForm,
)
from inventory_frontend.purchases import (
    add_items,
    delete_purchase,
    describe_purchase,
    get_purchases,
)
from inventory_frontend.status_actions import build_action
from inventory_frontend.views.mixins import StaffViewMixin
from inventory_frontend.views.orders import get_size_categories
from inventory_frontend.views.purchases import store_documents
from inventory_frontend.views.rentals import get_assets


class PurchaseDetailView(StaffViewMixin, View):
    """Everything about one purchase, with what has to be done next."""

    def get(self, request, pk):
        return self.show(self.get_purchase())

    def post(self, request, pk):
        handlers = {
            "save_draft": self.save_draft,
            "receive": self.receive,
            "add_item": self.add_item,
            "cancel_unpaid": self.cancel_item,
            "cancel_paid": self.cancel_item,
            "restore": self.restore_item,
            "invoice": self.save_invoice,
            "upload": self.upload,
            "delete_document": self.delete_document,
            "finish": self.finish,
            "reopen": self.reopen,
            "delete": self.delete,
        }
        self.action, _separator, self.item_pk = request.POST.get(
            "action", ""
        ).partition(":")
        if self.action not in handlers:
            raise Http404
        purchase = self.get_purchase()
        return handlers[self.action](request, purchase) or redirect(purchase)

    def get_purchase(self):
        return get_object_or_404(get_purchases(), pk=self.kwargs["pk"])

    def get_receive_action(self, purchase):
        action = build_action(
            "receive",
            _("Put in the inventory"),
            "fa-box-open",
            [AssetStates.AVAILABLE, AssetStates.UNDER_REVIEW],
            ["location"],
        )
        action["comments"] = _("Purchased from %(supplier)s") % {
            "supplier": purchase.title
        }
        action["empty_location"] = _("No location")
        return action

    def show(self, purchase, **context):
        describe_purchase(purchase)
        errors = context.pop("receive_errors", {})
        invoice_form = context.pop("invoice_form", None) or PurchaseInvoiceForm(
            instance=purchase
        )
        choices = PurchaseLineForm.get_choices()
        add_suggestions(purchase, purchase.awaited)
        for item in purchase.awaited:
            item.error = errors.get(item.pk)
            item.form = DeliveredItemForm(item, choices=choices)
        for item in purchase.rows:
            if f"price-{item.pk}" in invoice_form.fields:
                item.price_field = invoice_form[f"price-{item.pk}"]
                item.price_field.field.widget.attrs["data-same"] = getattr(
                    item, "same_key", ""
                )
        buy_backs = [item.asset for item in purchase.awaited if item.is_buy_back]
        return render(
            self.request,
            "purchase_detail.html",
            {
                "purchase": purchase,
                "action": self.get_receive_action(purchase),
                "locations": get_location_tree(),
                "today": timezone.localdate(),
                "invoice_form": invoice_form,
                "payment_fields": [
                    invoice_form[name]
                    for name in ("paid_on", "invoice_date", "invoice_number")
                ],
                "customs_fields": [
                    invoice_form[name] for name in ("customs_costs", "import_vat")
                ],
                "has_customs": any(
                    (
                        purchase.customs_costs,
                        purchase.import_vat,
                        purchase.is_foreign,
                        purchase.price_vat == PriceVat.NONE,
                        invoice_form.errors,
                    )
                ),
                "extra_line": PurchaseLineForm(choices=choices),
                "size_categories": get_size_categories(),
                "received": get_assets(self.request.GET.getlist("received")),
                "buy_backs": [asset.name for asset in buy_backs],
                "unbooked_sales": [
                    asset.name
                    for asset in buy_backs
                    if asset.moneybird_asset_id and not asset.disposal
                ],
                "moneybird_invoice": build_purchase_invoice(purchase),
            }
            | context,
        )

    def save_draft(self, request, purchase):
        save_draft(purchase, request.POST, PurchaseLineForm.get_choices())
        return redirect(f"{purchase.get_absolute_url()}#receive")

    def receive(self, request, purchase):
        self.save_draft(request, purchase)
        form = StatusChangeForm(request.POST)
        try:
            with transaction.atomic():
                Purchase.objects.select_for_update().get(pk=purchase.pk)
                purchase = self.get_purchase()
                received = read_received(purchase, request.POST)
                if not received:
                    return self.show(
                        purchase,
                        receive_error=_("Fill in the number of what is delivered."),
                    )
                if not form.is_valid():
                    errors = [e for errors in form.errors.values() for e in errors]
                    return self.show(purchase, receive_error=" ".join(errors))
                options = self.get_receive_action(purchase)["options"]
                if form.cleaned_data["new_status"] not in [o["value"] for o in options]:
                    raise Http404
                assets = receive_items(purchase, received, form)
        except ReceiveError as error:
            return self.show(self.get_purchase(), receive_errors=error.errors)
        if purchase.is_trial:
            messages.success(
                request,
                _("Practised with: %(names)s. Nothing changed in the inventory.")
                % {"names": ", ".join(received.values())},
            )
            return None
        names = urlencode({"received": [asset.pk for asset in assets]}, doseq=True)
        return redirect(f"{purchase.get_absolute_url()}?{names}")

    def add_item(self, request, purchase):
        """Something is delivered that is not part of the order."""
        response = self.save_draft(request, purchase)
        lines = PurchaseLineForm.from_rows(request.POST, PurchaseLineForm.get_choices())
        if not lines:
            messages.error(request, _("Fill in what else was delivered."))
        for line in lines:
            if not line.is_valid():
                return self.show(self.get_purchase(), extra_line=line)
        add_items(purchase, lines, is_extra=True)
        return response

    def get_item(self, purchase, **conditions):
        if not self.item_pk.isdecimal():
            raise Http404
        return get_object_or_404(
            purchase.items, pk=self.item_pk, delivered_on__isnull=True, **conditions
        )

    def cancel_item(self, request, purchase):
        """Something is not coming. If it was paid, the other items cost more."""
        response = self.save_draft(request, purchase)
        item = self.get_item(purchase)
        if item.is_extra and self.action == "cancel_unpaid":
            item.delete()
        else:
            item.is_cancelled = True
            if self.action == "cancel_unpaid":
                item.price = None
            item.save()
        update_purchase_values(self.get_purchase())
        return response

    def restore_item(self, request, purchase):
        item = self.get_item(purchase, is_cancelled=True)
        item.is_cancelled = False
        item.save()
        update_purchase_values(self.get_purchase())

    def save_invoice(self, request, purchase):
        form = PurchaseInvoiceForm(request.POST, instance=purchase)
        if not form.is_valid():
            return self.show(self.get_purchase(), invoice_form=form)
        with transaction.atomic():
            form.save()
            update_purchase_values(self.get_purchase())
        messages.success(request, _("The prices and the payment are saved."))
        return None

    def upload(self, request, purchase):
        stored = store_documents(request, purchase)
        if stored:
            messages.success(
                request,
                ngettext(
                    "%(count)s file uploaded.", "%(count)s files uploaded.", stored
                )
                % {"count": stored},
            )
        if not request.FILES.getlist("files"):
            messages.error(request, _("Choose a PDF or a photo first."))

    def delete_document(self, request, purchase):
        pk = request.POST.get("document", "")
        if pk.isdecimal():
            get_object_or_404(purchase.documents, pk=pk).delete()
            messages.success(request, _("The file is deleted."))

    def finish(self, request, purchase):
        purchase.finished_on = timezone.localdate()
        purchase.save(update_fields=["finished_on"])
        messages.success(request, _("The purchase is finished."))
        return redirect("inventory_frontend:purchases")

    def reopen(self, request, purchase):
        purchase.finished_on = None
        purchase.save(update_fields=["finished_on"])

    def delete(self, request, purchase):
        if not describe_purchase(purchase).can_be_deleted:
            messages.error(
                request,
                _(
                    "This cannot be deleted, because something was delivered already or "
                    "because it is part of a sale."
                ),
            )
            return None
        delete_purchase(purchase)
        messages.success(request, _("The purchase is deleted."))
        return redirect("inventory_frontend:purchases")


class PurchaseDocumentView(StaffViewMixin, View):
    def get(self, request, pk, document_pk):
        document = get_object_or_404(
            PurchaseDocument, pk=document_pk, purchase__in=get_purchases().filter(pk=pk)
        )
        content_type, _encoding = mimetypes.guess_type(document.file.name)
        try:
            file = document.file.open("rb")
        except FileNotFoundError as e:
            raise Http404 from e
        response = FileResponse(file, filename=document.name, content_type=content_type)
        response["Cache-Control"] = "private, no-store"
        return response
