import uuid

from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import FormView, ListView, TemplateView

from inventory.models.asset import Asset, AssetStates
from inventory.services import find_assets_by_number
from inventory_frontend.forms import HandOutForm
from inventory_frontend.rentals import (
    LOCATIONS_KEY,
    confirm_rental,
    describe_renters,
    get_handed_out_assets,
    get_latest_status_changes,
    get_open_renters,
    get_registration_url,
    get_sharing_options,
    get_undoable_changes,
    group_handed_out,
    hand_out,
    make_qr_code,
    undo_hand_out,
)
from inventory_frontend.status_actions import ARCHIVED_STATES
from inventory_frontend.views.lists import EndlessListMixin
from inventory_frontend.views.mixins import StaffViewMixin, warn_about_later_status
from inventory_frontend.views.tickets import MONEYBIRD_ERRORS, handle_changed_details
from new_rental_customers.models import NewRentalCustomer

OPENED_KEY = "rentals_opened"


def get_assets(ids):
    """The assets with these ids, in the same order."""
    pks = []
    for value in ids:
        try:
            pks.append(uuid.UUID(value))
        except ValueError:
            continue
    assets = Asset.objects.select_related("category", "size").in_bulk(pks)
    return [assets[pk] for pk in dict.fromkeys(pks) if pk in assets]


def count_rentals():
    renters = get_open_renters().count()
    handed_out = get_handed_out_assets().count()
    return {
        "to-process": renters + handed_out,
        "renters": renters,
        "handed-out": handed_out,
    }


class HandOutView(StaffViewMixin, FormView):
    """Record that a customer takes along an instrument, and give them the form."""

    template_name = "hand_out.html"
    form_class = HandOutForm

    def get_initial(self):
        assets = Asset.objects.filter(name__in=self.request.GET.getlist("asset"))
        initial = {"assets": list(assets.select_related("category", "size"))}
        for change in get_latest_status_changes(self.get_earlier()).values():
            initial |= {"comments": change.comments, "status_date": change.status_date}
        return initial

    def get_earlier(self):
        """What this customer already took along."""
        is_post = self.request.method == "POST"
        params = self.request.POST if is_post else self.request.GET
        return [
            asset
            for asset in get_assets(params.getlist("with"))
            if asset.current_status == AssetStates.ISSUED_UNPROCESSED
        ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["to_process_count"] = count_rentals()["to-process"]
        done = get_assets(self.request.GET.getlist("done"))
        if done and self.request.method == "GET":
            context["done"] = done
            context["sharing"] = get_sharing_options(done)
            context["can_undo"] = len(get_undoable_changes(done)) == len(done)
            return context
        context["earlier"] = self.get_earlier()
        form = context["form"]
        context["chosen_assets"] = (
            get_assets(form.data.getlist("assets"))
            if form.is_bound
            else form.initial["assets"]
        )
        return context

    def post(self, request, *args, **kwargs):
        if request.POST.get("action") == "undo":
            return self.undo(request)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        data = form.cleaned_data
        assets = data["handed_out"]
        earlier = self.get_earlier()
        locations = hand_out(
            assets, data["status_date"], data["comments"].strip(), earlier
        )
        self.request.session[LOCATIONS_KEY] = (
            self.request.session.get(LOCATIONS_KEY, {}) | locations
        )
        done = [
            asset
            for asset in assets
            if asset.current_status == AssetStates.ISSUED_UNPROCESSED
        ]
        outdated = [asset for asset in assets if asset not in done]
        if outdated:
            warn_about_later_status(self.request, outdated)
        pks = dict.fromkeys(asset.pk for asset in [*earlier, *done])
        if not pks:
            return redirect("inventory_frontend:hand_out")
        query = urlencode({"done": list(pks)}, doseq=True)
        return redirect(f"{reverse('inventory_frontend:hand_out')}?{query}")

    def undo(self, request):
        assets = get_assets(request.POST.getlist("assets"))
        undone = undo_hand_out(assets, request.session.get(LOCATIONS_KEY, {}))
        if undone:
            messages.success(
                request,
                _("Undone. This is no longer handed out: %(names)s")
                % {"names": ", ".join(asset.name for asset in undone)},
            )
        return redirect("inventory_frontend:hand_out")


class HandOutCardView(StaffViewMixin, TemplateView):
    """A card to print, with the QR code of the form for customers."""

    template_name = "hand_out_card.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["small"] = self.request.GET.get("size") == "small"
        context["copies"] = range(8 if context["small"] else 1)
        context["url"] = get_registration_url()
        context["qr"] = make_qr_code(context["url"])
        return context


class RentalListView(EndlessListMixin, StaffViewMixin, ListView):
    """What still has to be processed, after instruments were handed out."""

    context_object_name = "tickets"
    paginate_by = 20

    def get_template_names(self):
        if self.list_part:
            return ["partials/rental_items.html"]
        return ["rentals.html"]

    def get_queryset(self):
        opened = None
        if self.list_part:
            opened = parse_datetime(self.request.session.get(OPENED_KEY, ""))
        else:
            self.request.session[OPENED_KEY] = timezone.now().isoformat()
        return (
            get_open_renters(closed_since=opened)
            .select_related("contact")
            .prefetch_related("assets")
            .order_by("-date_created", "-pk")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["tickets"] = describe_renters(context["tickets"])
        if self.list_part:
            return context
        handed_out = list(
            get_handed_out_assets()
            .select_related("category", "size")
            .defer("moneybird_data", "raw_data")
            .order_by("-status_since", "name")
        )
        context["handed_out"] = group_handed_out(handed_out)
        context["handed_out_count"] = len(handed_out)
        context["renter_count"] = context["paginator"].count
        context["to_process_count"] = context["renter_count"] + len(handed_out)
        return context


class RentalProcessView(StaffViewMixin, View):
    """Process the registration of one renter."""

    def get(self, request, pk):
        return redirect("inventory_frontend:ticket_detail", pk)

    def post(self, request, pk):
        self.rented = []
        error = None
        try:
            with transaction.atomic():
                ticket = self.get_ticket(pk)
                if not ticket.closed:
                    error = self.process(request, ticket)
        except MONEYBIRD_ERRORS as e:
            error = _("Moneybird gave an error: %(error)s") % {"error": e}
            ticket = self.get_ticket(pk, lock=False)
        if not request.htmx:
            if error:
                messages.error(request, error)
            return redirect("inventory_frontend:rentals")
        describe_renters([ticket])
        context = {"ticket": ticket, "rented": self.rented, "error": error}
        if ticket.closed:
            context["counts"] = count_rentals()
        return render(request, "partials/rental.html", context)

    def get_ticket(self, pk, lock=True):
        tickets = NewRentalCustomer.objects.all()
        if lock:
            tickets = tickets.select_for_update()
        return get_object_or_404(tickets, pk=pk)

    def process(self, request, ticket):
        action = request.POST.get("action")
        if action in ("accept_details", "reject_details"):
            handle_changed_details(ticket, action)
        elif action == "close":
            ticket.close()
        elif action == "confirm":
            return self.confirm(request, ticket)
        else:
            raise Http404
        return None

    def confirm(self, request, ticket):
        numbers = request.POST.get("numbers", "").strip()
        chosen, unknown = find_assets_by_number(numbers)
        if unknown or (numbers and not chosen):
            return _("We do not know this number: %(names)s") % {
                "names": ", ".join(unknown) or numbers
            }
        archived = [a.name for a in chosen if a.current_status in ARCHIVED_STATES]
        if archived:
            return _("This was already sold or amortized: %(names)s") % {
                "names": ", ".join(archived)
            }
        if ticket.contact is None:
            return _("No contact is linked to this ticket.")
        describe_renters([ticket])
        if not chosen and not ticket.to_rent:
            return _("Type the number of the instrument.")
        self.rented = confirm_rental(ticket, chosen)
        return None
