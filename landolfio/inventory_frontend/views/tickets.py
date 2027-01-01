import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View
from django.views.generic import DetailView, FormView, ListView

from inventory.models.asset import Asset, AssetStates
from inventory.numbers import shorten_registration
from inventory_frontend.forms import (
    NewCustomerTicketForm,
    NewRentalCustomerTicketForm,
    TicketForm,
)
from inventory_frontend.queries import with_current_status
from inventory_frontend.templatetags.inventory_tags import get_status_types
from inventory_frontend.views.lists import EndlessListMixin
from inventory_frontend.views.mixins import StaffViewMixin
from moneybird.administration import Administration, MoneybirdNotConfiguredError
from new_customers.models import NewCustomer
from new_customers.views import NewCustomerRegistrationView
from new_rental_customers.forms import NewRentalCustomerForm
from new_rental_customers.models import NewRentalCustomer
from new_rental_customers.requirements import DONE, get_requirements
from new_rental_customers.services import get_initial_rental
from tickets.models import Ticket

MONEYBIRD_ERRORS = (Administration.Error, MoneybirdNotConfiguredError)

KINDS = {
    "renter": {
        "label": gettext_lazy("New renters"),
        "title": gettext_lazy("New renter"),
        "icon": "fa-handshake",
        "form": NewRentalCustomerTicketForm,
        "filter": Q(newcustomer__newrentalcustomer__isnull=False),
    },
    "customer": {
        "label": gettext_lazy("New customers"),
        "title": gettext_lazy("New customer"),
        "icon": "fa-user-plus",
        "form": NewCustomerTicketForm,
        "filter": Q(
            newcustomer__isnull=False, newcustomer__newrentalcustomer__isnull=True
        ),
    },
    "other": {
        "label": gettext_lazy("Other tickets"),
        "title": gettext_lazy("Other ticket"),
        "icon": "fa-ticket",
        "form": TicketForm,
        "filter": Q(newcustomer__isnull=True),
    },
}

ORDER = {
    "open": [F("date_due").asc(nulls_last=True), "-date_created"],
    "postponed": ["date_due", "-date_created"],
    "closed": [F("date_closed").desc(nulls_last=True)],
}


def get_states():
    """The filters for open, postponed and closed tickets."""
    today = timezone.localdate()
    return {
        "open": {
            "label": _("Open tickets"),
            "icon": "fa-inbox",
            "filter": Q(closed=False)
            & (Q(date_due__isnull=True) | Q(date_due__lte=today)),
        },
        "postponed": {
            "label": _("Postponed"),
            "icon": "fa-clock",
            "filter": Q(closed=False, date_due__gt=today),
        },
        "closed": {
            "label": _("Closed tickets"),
            "icon": "fa-circle-check",
            "filter": Q(closed=True),
        },
    }


def get_open_tickets():
    return Ticket.objects.filter(get_states()["open"]["filter"])


def get_kind(ticket):
    if isinstance(ticket, NewRentalCustomer):
        return "renter"
    return "customer" if isinstance(ticket, NewCustomer) else "other"


def get_ticket(pk):
    """A ticket as the most specific kind of ticket that it is."""
    return get_object_or_404(
        Ticket.objects.select_subclasses().select_related(
            "ticket_type", "contact", "assigned_to", "created_by"
        ),
        pk=pk,
    )


def search_tickets(tickets, query):
    for word in query.split():
        condition = (
            Q(description__icontains=word)
            | Q(ticket_type__name__icontains=word)
            | Q(contact__first_name__icontains=word)
            | Q(contact__last_name__icontains=word)
            | Q(contact__company_name__icontains=word)
            | Q(newcustomer__newrentalcustomer__instrument_numbers__icontains=word)
            | Q(
                pk__in=Ticket.assets.through.objects.filter(
                    asset__name__icontains=shorten_registration(word)
                ).values("ticket")
            )
        )
        number = word.removeprefix("#")
        if number.isdecimal() and len(number) < 10:
            condition |= Q(pk=int(number))
        tickets = tickets.filter(condition)
    return tickets


def handle_changed_details(ticket, action):
    """Take over the contact details that the customer filled in, or forget them."""
    with transaction.atomic():
        if action == "accept_details":
            ticket.accept_changed_details()
        else:
            ticket.reject_changed_details()


class TicketListView(EndlessListMixin, StaffViewMixin, ListView):
    context_object_name = "tickets"

    def get_template_names(self):
        if self.list_part:
            return ["partials/ticket_items.html"]
        return ["tickets.html"]

    def get_queryset(self):
        params = self.request.GET
        self.states = get_states()
        self.state = params.get("state")
        if self.state not in self.states:
            self.state = "open"
        self.kind = params.get("kind") if params.get("kind") in KINDS else ""
        self.query = params.get("q", "").strip()
        self.mine = "mine" in params

        tickets = search_tickets(Ticket.objects.all(), self.query)
        if self.mine:
            tickets = tickets.filter(assigned_to=self.request.user)
        self.found = tickets
        tickets = tickets.filter(self.states[self.state]["filter"])
        self.in_state = tickets
        if self.kind:
            tickets = tickets.filter(KINDS[self.kind]["filter"])

        return (
            tickets.select_subclasses()
            .select_related("ticket_type", "contact", "assigned_to")
            .prefetch_related("assets")
            .order_by(*ORDER[self.state], "-pk")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for ticket in context["tickets"]:
            ticket.kind = KINDS[get_kind(ticket)]
        context["today"] = timezone.localdate()
        if self.list_part:
            return context

        states = self.found
        if self.kind:
            states = states.filter(KINDS[self.kind]["filter"])
        state_counts = states.aggregate(
            **{
                name: Count("pk", filter=state["filter"], distinct=True)
                for name, state in self.states.items()
            }
        )
        kind_counts = self.in_state.aggregate(
            **{
                name: Count("pk", filter=kind["filter"], distinct=True)
                for name, kind in KINDS.items()
            }
        )
        context["states"] = [
            {**state, "name": name, "count": state_counts[name]}
            for name, state in self.states.items()
        ]
        context["kinds"] = [
            {**kind, "name": name, "count": kind_counts[name]}
            for name, kind in KINDS.items()
        ]
        context["state"] = self.state
        context["kind"] = self.kind
        context["query"] = self.query
        context["mine"] = self.mine
        return context


class TicketDetailView(StaffViewMixin, DetailView):
    template_name = "ticket_detail.html"
    context_object_name = "ticket"

    def get_object(self, queryset=None):
        return get_ticket(self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        ticket = self.object
        kind = get_kind(ticket)
        assets = list(
            with_current_status(Asset.objects.filter(tickets=ticket))
            .select_related("category", "collection", "size")
            .prefetch_related("attachments")
            .order_by("name")
        )
        status_types = get_status_types(self.request)
        for asset in assets:
            asset._status_types_by_slug = status_types
        context["kind"] = KINDS[kind]
        context["is_customer"] = kind in ("customer", "renter")
        context["is_renter"] = kind == "renter"
        context["assets"] = assets
        context["today"] = timezone.localdate()
        context["is_postponed"] = bool(
            not ticket.closed and ticket.date_due and ticket.date_due > context["today"]
        )
        context["users"] = get_user_model().objects.filter(
            Q(is_active=True) | Q(pk=ticket.assigned_to_id)
        )
        if kind == "renter" and ticket.contact and not ticket.closed:
            to_rent = [
                asset
                for asset in assets
                if asset.effective_status
                not in (
                    AssetStates.ISSUED_RENT,
                    AssetStates.SOLD,
                    AssetStates.AMORTIZED,
                )
            ]
            context["to_rent"] = to_rent
            context["to_rent_ids"] = json.dumps([str(asset.pk) for asset in to_rent])
            context["rent_status"] = AssetStates.ISSUED_RENT
        return context

    def post(self, request, *args, **kwargs):
        self.object = ticket = self.get_object()
        action = request.POST.get("action")
        try:
            if action == "close" and not ticket.closed:
                ticket.close()
                messages.success(request, _("The ticket is closed."))
                return redirect("inventory_frontend:tickets")
            if action == "reopen" and ticket.closed:
                ticket.reopen()
                messages.success(request, _("The ticket is open again."))
            elif action == "postpone" and not ticket.closed:
                self.postpone(request, ticket)
            elif action == "assign" and not ticket.closed:
                self.assign(request, ticket)
            elif action == "accept_details" and get_kind(ticket) != "other":
                handle_changed_details(ticket, action)
                messages.success(request, _("The contact details are changed."))
            elif action == "reject_details" and get_kind(ticket) != "other":
                handle_changed_details(ticket, action)
                messages.success(request, _("The contact details stay the same."))
            elif action == "mandate_link" and get_kind(ticket) != "other":
                return self.show_mandate_link(ticket)
        except MONEYBIRD_ERRORS as e:
            messages.error(
                request, _("Moneybird gave an error: %(error)s") % {"error": e}
            )
        return redirect(ticket.get_absolute_url())

    def postpone(self, request, ticket):
        value = request.POST.get("date_due", "")
        try:
            day = parse_date(value) if value else None
        except ValueError:
            day = None
        if value and day is None:
            messages.error(request, _("Enter a valid date."))
            return
        ticket.date_due = day
        ticket.save()
        if day and day > timezone.localdate():
            messages.success(
                request,
                _("The ticket is postponed until %(date)s.")
                % {"date": day.strftime("%d-%m-%Y")},
            )
        elif day is None:
            messages.success(request, _("The ticket is no longer postponed."))

    def assign(self, request, ticket):
        value = request.POST.get("assigned_to", "")
        user = None
        if value.isdecimal():
            user = get_user_model().objects.filter(pk=value, is_active=True).first()
        if value and user is None:
            messages.error(request, _("Choose a person from the list."))
            return
        ticket.assigned_to = user
        ticket.save()

    def show_mandate_link(self, ticket):
        if not (ticket.contact and ticket.contact.moneybird_id):
            messages.error(self.request, _("This contact is not on Moneybird yet."))
            return redirect(ticket.get_absolute_url())
        url = ticket.contact.get_payments_mandate_url()
        return self.render_to_response(self.get_context_data(mandate_url=url))


class TicketRequirementsView(StaffViewMixin, View):
    """What is arranged for a new renter, which takes a while to look up on Moneybird."""

    def get(self, request, pk):
        ticket = get_ticket(pk)
        if get_kind(ticket) != "renter" or not ticket.contact:
            raise Http404
        requirements = get_requirements(ticket)
        return render(
            request,
            "partials/ticket_requirements.html",
            {
                "ticket": ticket,
                "requirements": requirements,
                "is_ready": all(item.state == DONE for item in requirements),
            },
        )


class TicketFormView(StaffViewMixin, FormView):
    template_name = "ticket_form.html"
    ticket = None

    def get_form_class(self):
        return KINDS[self.kind]["form"]

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.ticket
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["ticket"] = self.ticket
        context["kind"] = KINDS[self.kind]
        context["kind_name"] = self.kind
        return context

    def form_valid(self, form):
        try:
            with transaction.atomic():
                ticket = form.save()
        except MONEYBIRD_ERRORS as e:
            form.add_error(None, _("Moneybird gave an error: %(error)s") % {"error": e})
            return self.form_invalid(form)
        messages.success(self.request, _("The ticket is saved."))
        return redirect(ticket.get_absolute_url())


class TicketCreateView(TicketFormView):
    def dispatch(self, request, *args, **kwargs):
        self.kind = kwargs["kind"]
        if self.kind not in KINDS:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        assets = Asset.objects.filter(name__in=self.request.GET.getlist("asset"))
        return {"assets": list(assets)}

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)


class TicketUpdateView(TicketFormView):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.ticket = get_ticket(kwargs["pk"])
            self.kind = get_kind(self.ticket)
            if self.ticket.closed:
                messages.error(request, _("Reopen the ticket first to change it."))
                return redirect(self.ticket.get_absolute_url())
        return super().dispatch(request, *args, **kwargs)


class TicketRegisterView(StaffViewMixin, NewCustomerRegistrationView):
    """Register a new customer or renter, together with their contact details."""

    template_name = "ticket_register.html"

    def dispatch(self, request, *args, **kwargs):
        self.kind = kwargs["kind"]
        if self.kind not in ("customer", "renter"):
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_form_class(self):
        if self.kind == "renter":
            return NewRentalCustomerForm
        return super().get_form_class()

    def get_initial(self):
        if self.kind == "renter":
            return get_initial_rental(self.request.GET)
        return super().get_initial()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["kind"] = KINDS[self.kind]
        context["kind_name"] = self.kind
        return context

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)

    def registered(self, obj, is_new=True):
        messages.success(self.request, _("The ticket is saved."))
        return redirect(obj.get_absolute_url())
