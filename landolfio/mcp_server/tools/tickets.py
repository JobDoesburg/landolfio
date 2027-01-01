"""What Claude can do with tickets, with the same forms and searches as the website."""

from urllib.parse import urlencode

from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.urls import reverse

from accounting.models.contact import Contact
from inventory.numbers import find_asset_by_number
from inventory_frontend.views.tickets import (
    KINDS,
    MONEYBIRD_ERRORS,
    ORDER,
    get_kind,
    get_states,
)
from inventory_frontend.views.tickets import get_ticket as read_ticket
from inventory_frontend.views.tickets import search_tickets as find_tickets
from mcp_server.tools.base import DATE, ToolError, raise_form_errors, tool
from tickets.models import Ticket

PAGE_SIZE = 25
EXTRA_FIELDS = (
    "language",
    "wants_sepa_mandate",
    "instrument_numbers",
    "date_received",
    "rental_price",
    "affiliate_name",
    "wants_reduced_liability",
)
ID = {"type": "integer", "description": "The id of the ticket"}
RENTER = "Only for a new renter"
DETAILS = {
    "ticket_type": {
        "type": ["integer", "null"],
        "description": "Only for the kind other",
    },
    "description": {
        "type": "string",
        "description": "The whole text. It replaces the text of an existing ticket, so "
        "repeat what has to stay",
    },
    "assets": {
        "type": "array",
        "items": {"type": "string"},
        "description": "All the numbers of the assets that it is about, such as C12",
    },
    "contact": {
        "type": ["integer", "null"],
        "description": "Id of the customer, which is required for a new customer or "
        "renter",
    },
    "date_due": {
        "type": ["string", "null"],
        "description": "Postpone the ticket until this day, YYYY-MM-DD",
    },
    "assigned_to": {
        "type": ["integer", "null"],
        "description": "Id of the user who does this",
    },
    "wants_sepa_mandate": {
        "type": "boolean",
        "description": "Only for a new customer or renter",
    },
    "instrument_numbers": {
        "type": "string",
        "description": f"{RENTER}: the numbers as the customer wrote them",
    },
    "date_received": DATE | {"description": f"{RENTER}, YYYY-MM-DD"},
    "rental_price": {"type": ["number", "null"], "description": RENTER},
    "affiliate_name": {
        "type": "string",
        "description": f"{RENTER}: from whom the asset was received",
    },
    "wants_reduced_liability": {"type": "boolean", "description": RENTER},
}


def get_user_name(user):
    return user and (user.get_full_name() or user.get_username())


def get_ticket_or_error(pk):
    try:
        return read_ticket(pk)
    except Http404 as e:
        raise ToolError(f"There is no ticket {pk}.") from e


def summarize_ticket(ticket):
    return {
        "id": ticket.pk,
        "kind": get_kind(ticket),
        "type": ticket.ticket_type and ticket.ticket_type.name,
        "description": ticket.description,
        "contact": ticket.contact and str(ticket.contact),
        "assets": [asset.name for asset in ticket.assets.all()],
        "assigned_to": get_user_name(ticket.assigned_to),
        "created_at": ticket.date_created,
        "date_due": ticket.date_due,
        "closed": ticket.closed,
        "url": f"{settings.BASE_URL}{ticket.get_absolute_url()}",
    }


def describe_ticket(pk):
    """Everything about one ticket, after reading it again."""
    ticket = read_ticket(pk)
    details = summarize_ticket(ticket) | {
        "created_by": get_user_name(ticket.created_by),
        "closed_at": ticket.date_closed,
    }
    contact = ticket.contact
    if contact:
        details["contact"] = {
            "id": contact.pk,
            "name": str(contact),
            "phone": contact.phone,
            "email": contact.email,
        }
    for name in EXTRA_FIELDS:
        if hasattr(ticket, name):
            details[name] = getattr(ticket, name)
    if get_kind(ticket) != "other":
        details["changed_contact_details"] = ticket.changed_details
    return details


@tool(
    "Search tickets",
    {
        "query": {
            "type": "string",
            "description": "Words that all have to match, such as a customer, the number "
            "of an asset or a part of the description",
        },
        "state": {
            "type": "string",
            "enum": [*ORDER, "all"],
            "description": "Open if it is not given, which leaves out postponed and "
            "closed tickets. Use all for the history of a customer or an asset",
        },
        "kind": {"type": "string", "enum": list(KINDS)},
        "assigned_to_me": {"type": "boolean"},
        "page": {"type": "integer"},
    },
    with_user=True,
    readOnlyHint=True,
)
def search_tickets(
    user, query="", state="open", kind=None, assigned_to_me=False, page=1
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """
    Find tickets, 25 on a page, with the total count. New renters and customers
    registered themselves; the other tickets are things to do, such as repairs.
    """
    tickets = find_tickets(Ticket.objects.all(), query)
    if state != "all":
        tickets = tickets.filter(get_states()[state]["filter"])
    if kind:
        tickets = tickets.filter(KINDS[kind]["filter"])
    if assigned_to_me:
        tickets = tickets.filter(assigned_to=user)
    page = max(page, 1)
    found = (
        tickets.select_subclasses()
        .select_related("ticket_type", "contact", "assigned_to")
        .prefetch_related("assets")
        .order_by(*ORDER.get(state, ["closed", "-date_created"]), "-pk")
    )
    params = {
        "q": query,
        "state": "" if state == "all" else state,
        "kind": kind,
        "mine": assigned_to_me,
    }
    params = urlencode({name: value for name, value in params.items() if value})
    return {
        "count": tickets.count(),
        "page": page,
        "url": f"{settings.BASE_URL}{reverse('inventory_frontend:tickets')}?{params}",
        "tickets": [
            summarize_ticket(ticket)
            for ticket in found[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
        ],
    }


@tool("View ticket", {"id": ID}, ["id"], readOnlyHint=True)
def get_ticket(id):  # pylint: disable=redefined-builtin
    """
    Everything about one ticket, with how to reach the customer. Contact details that a
    known customer changed can only be accepted on the website.
    """
    return describe_ticket(get_ticket_or_error(id).pk)


def find_assets(numbers):
    assets = {number: find_asset_by_number(number) for number in numbers}
    unknown = [number for number, asset in assets.items() if asset is None]
    if unknown:
        raise ToolError(f"There is no asset with the number {', '.join(unknown)}.")
    return [asset.pk for asset in assets.values()]


def save_ticket(form_class, instance, details):
    """Save a ticket in which only these details are changed."""
    form = form_class(instance=instance)
    data = {name: form[name].value() for name in form.fields if name != "contact_name"}
    data["assets"] = [getattr(asset, "pk", asset) for asset in data["assets"] or []]
    if "assets" in details:
        details["assets"] = find_assets(details["assets"])
    if "contact" in details:
        contact = details.pop("contact")
        if contact is not None and not Contact.objects.filter(pk=contact).exists():
            raise ToolError("There is no contact with this id.")
        details["contact_id"] = contact
    for name in details:
        if name not in form.fields:
            raise ToolError(f"{name} cannot be set for this kind of ticket.")
    form = form_class(data | details, instance=form.instance)
    raise_form_errors(form)
    return form.save()


@tool(
    "Create ticket",
    {
        "kind": {
            "type": "string",
            "enum": list(KINDS),
            "description": "Other if it is not given",
        },
        **DETAILS,
    },
    with_user=True,
)
def create_ticket(user, kind="other", **details):
    """
    Add a ticket. Without assets, it is linked to the assets of which the number is in
    the description.
    """
    form_class = KINDS[kind]["form"]
    ticket = form_class.Meta.model(created_by=user)
    try:
        with transaction.atomic():
            ticket = save_ticket(form_class, ticket, details)
    except MONEYBIRD_ERRORS as e:
        raise ToolError(f"Moneybird gave an error: {e}") from e
    return describe_ticket(ticket.pk)


@tool(
    "Change ticket",
    {
        "id": ID,
        "closed": {
            "type": "boolean",
            "description": "Close or reopen the ticket. Only close it when everything "
            "that it is about was done",
        },
        **DETAILS,
    },
    ["id"],
    destructiveHint=True,
    idempotentHint=True,
)
def update_ticket(id, closed=None, **details):  # pylint: disable=redefined-builtin
    """
    Change, postpone, assign, close or reopen a ticket. What is not given stays the same.
    """
    ticket = get_ticket_or_error(id)
    if ticket.closed and closed is not False and details:
        raise ToolError("Reopen the ticket first to change it.")
    try:
        with transaction.atomic():
            if ticket.closed and closed is False:
                ticket.reopen()
            if details:
                form_class = KINDS[get_kind(ticket)]["form"]
                ticket = save_ticket(form_class, ticket, details)
            if closed and not ticket.closed:
                ticket.close()
    except MONEYBIRD_ERRORS as e:
        raise ToolError(f"Moneybird gave an error: {e}") from e
    return describe_ticket(ticket.pk)
