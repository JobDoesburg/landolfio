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
from inventory.numbers import find_assets_by_number
from inventory.models.location import get_location_tree
from inventory_frontend.forms import HandOutForm, StatusChangeForm
from inventory_frontend.rentals import (
    LOCATIONS_KEY,
    LaterStatusError,
    apply_to_all,
    confirm_rental,
    describe_outcome,
    describe_renters,
    get_contact,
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
from inventory_frontend.status_actions import ARCHIVED_STATES, get_handed_out_actions
from inventory_frontend.views.lists import EndlessListMixin
from inventory_frontend.views.mixins import (
    StaffViewMixin,
    describe_not_stopped,
    warn_about_later_status,
    warn_about_subscriptions,
)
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


def get_action(slug):
    return next((a for a in get_handed_out_actions() if a["slug"] == slug), None)


def get_form_context(action, key, assets, comments="", contact=None):
    """What is needed to show the form for an action, on a page with several forms."""
    return {
        "action": action
        | {
            "id": f"{action['slug']}-{key}",
            "comments": comments,
            "contact": contact,
        },
        "form_assets": assets,
        "locations": get_location_tree(),
        "photos": assets[0].photos if len(assets) == 1 else [],
        "today": timezone.localdate(),
    }


def choose_assets(request, assets):
    """The assets that were ticked in the form."""
    chosen = request.POST.getlist("asset")
    return [asset for asset in assets if str(asset.pk) in chosen]


def change_statuses(request, action, assets, default_comments=""):
    """Process the form for an action, and return the form and what went wrong."""
    if not assets:
        return None, _("Tick at least one instrument.")
    data = request.POST.copy()
    if not data.get("comments", "").strip():
        data["comments"] = default_comments
    form = StatusChangeForm(data, assets=assets)
    if not form.is_valid():
        return form, " ".join(e for errors in form.errors.values() for e in errors)
    allowed = [option["value"] for option in action["options"]]
    if form.cleaned_data["new_status"] not in allowed:
        raise Http404
    try:
        apply_to_all(form, assets)
    except LaterStatusError as error:
        return form, _("The status changed after this date already: %(names)s") % {
            "names": error
        }
    return form, None


class HandOutView(StaffViewMixin, FormView):
    """Record that a customer takes along an instrument, and give them the form."""

    template_name = "hand_out.html"
    form_class = HandOutForm

    def get_initial(self):
        assets = Asset.objects.filter(name__in=self.request.GET.getlist("asset"))
        initial = {"assets": list(assets.select_related("category", "size"))}
        for change in get_latest_status_changes(self.get_earlier()).values():
            initial["status_date"] = change.status_date
        return initial

    def get_comments(self, assets):
        changes = get_latest_status_changes(assets).values()
        return next((change.comments for change in changes if change.comments), "")

    def get_earlier_contact(self, earlier, assets=()):
        """The customer that was chosen before, for these assets or just now."""
        changes = [
            *get_latest_status_changes(earlier).values(),
            *get_undoable_changes(assets).values(),
        ]
        return get_contact(changes)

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
            context["contact"] = get_contact(get_latest_status_changes(done).values())
            return context
        context["earlier"] = self.get_earlier()
        context["earlier_comments"] = self.get_comments(context["earlier"])
        context["earlier_contact"] = self.get_earlier_contact(context["earlier"])
        form = context["form"]
        if form.is_bound:
            context["contact"] = form.cleaned_data.get("contact")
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
        comments = data["all_comments"] or self.get_comments(earlier)
        contact = data["contact"]
        if not data["has_customer"]:
            contact = self.get_earlier_contact(earlier, assets)
        locations = hand_out(assets, data["status_date"], comments, contact, earlier)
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
        for text, still_issued in (
            (_("Undone. This is no longer handed out: %(names)s"), False),
            (_("Undone. This was already handed out before: %(names)s"), True),
        ):
            names = [
                asset.name
                for asset in undone
                if (asset.current_status == AssetStates.ISSUED_UNPROCESSED)
                == still_issued
            ]
            if names:
                messages.success(request, text % {"names": ", ".join(names)})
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
        context["actions"] = get_handed_out_actions()
        context["renter_count"] = context["paginator"].count
        context["to_process_count"] = context["renter_count"] + len(handed_out)
        return context


class HandedOutView(StaffViewMixin, View):
    """Process assets that were handed out together, without a registration."""

    def get(self, request):
        if not request.htmx:
            return redirect("inventory_frontend:rentals")
        group = self.get_group(request.GET.getlist("asset"))
        return self.render(group, get_action(request.GET.get("choose")))

    def post(self, request):
        action = get_action(request.POST.get("action"))
        if action is None:
            raise Http404
        ids = request.POST.getlist("group") or request.POST.getlist("asset")
        group = self.get_group(ids)
        error = None
        taken_back = []
        if group["assets"]:
            chosen = choose_assets(request, group["assets"])
            form, error = change_statuses(request, action, chosen)
            if not error:
                outcome = describe_outcome(
                    chosen,
                    form.cleaned_data["new_status"],
                    form.cleaned_data["contact"],
                )
                taken_back = form.taken_back
                group = self.get_group(ids) | {
                    "outcome": outcome,
                    "not_stopped": describe_not_stopped(taken_back),
                }
        if not request.htmx:
            if error:
                messages.error(request, error)
            warn_about_subscriptions(request, taken_back)
            return redirect("inventory_frontend:rentals")
        return self.render(group, action, error)

    def get_group(self, ids):
        assets = list(
            get_handed_out_assets()
            .filter(pk__in=[asset.pk for asset in get_assets(ids)])
            .select_related("category", "size")
            .order_by("name")
        )
        groups = group_handed_out(assets)
        return {
            "assets": assets,
            "note": next((group["note"] for group in groups if group["note"]), ""),
            "contact": next(filter(None, (group["contact"] for group in groups)), None),
            "query": urlencode([("asset", asset.pk) for asset in assets]),
            "outcome": "" if assets else _("This has already been processed."),
        }

    def render(self, group, action=None, error=None):
        context = {"group": group, "error": error, "actions": get_handed_out_actions()}
        if group["outcome"]:
            context["counts"] = count_rentals()
        elif action:
            comments = "" if action["slug"] == "return" else group["note"]
            if error:
                comments = self.request.POST.get("comments", "")
            assets = group["assets"]
            context |= get_form_context(
                action, assets[0].pk, assets, comments, group["contact"]
            )
        return render(self.request, "partials/handed_out.html", context)


class RentalProcessView(StaffViewMixin, View):
    """Process the registration of one renter."""

    def get(self, request, pk):
        if not request.htmx:
            return redirect("inventory_frontend:ticket_detail", pk)
        ticket = self.get_ticket(pk, lock=False)
        return self.render(ticket, get_action(request.GET.get("choose")))

    def post(self, request, pk):
        self.processed = []
        self.taken_back = []
        self.outcome = error = None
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
            warn_about_subscriptions(request, self.taken_back)
            return redirect("inventory_frontend:rentals")
        is_return = error and request.POST.get("action") == "return"
        return self.render(ticket, get_action("return") if is_return else None, error)

    def render(self, ticket, action=None, error=None):
        describe_renters([ticket])
        context = {"ticket": ticket, "error": error}
        if ticket.closed or getattr(self, "outcome", None):
            context["processed"] = getattr(self, "processed", [])
            context["outcome"] = getattr(self, "outcome", None)
            context["not_stopped"] = describe_not_stopped(
                getattr(self, "taken_back", [])
            )
            context["counts"] = count_rentals()
        elif action and action["slug"] == "return" and ticket.to_rent:
            assets = [item["asset"] for item in ticket.to_rent]
            comments = self.request.POST.get("comments", "")
            context |= get_form_context(action, ticket.pk, assets, comments)
        return render(self.request, "partials/rental.html", context)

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
            return self.confirm(request, ticket, AssetStates.ISSUED_RENT)
        elif action == "loan":
            return self.confirm(request, ticket, AssetStates.ISSUED_LOAN)
        elif action == "return":
            return self.take_back(request, ticket)
        else:
            raise Http404
        return None

    def take_back(self, request, ticket):
        describe_renters([ticket])
        to_rent = [item["asset"] for item in ticket.to_rent]
        if not to_rent:
            return _("The status of this instrument already changed.")
        assets = choose_assets(request, to_rent)
        comments = ""
        if ticket.contact:
            comments = _("Back from %(contact)s") % {"contact": ticket.contact}
        form, error = change_statuses(request, get_action("return"), assets, comments)
        if not error:
            others = [i["asset"] for i in ticket.items if i["asset"] not in assets]
            if len(assets) < len(to_rent):
                ticket.assets.set(others)
            else:
                ticket.assets.add(*assets, *others)
                ticket.close()
            self.processed = assets
            self.taken_back = assets
            self.outcome = describe_outcome(assets, form.cleaned_data["new_status"])
        return error

    def confirm(self, request, ticket, status):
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
        self.processed = confirm_rental(ticket, chosen, status)
        self.outcome = describe_outcome(self.processed, status, ticket.contact)
        return None
