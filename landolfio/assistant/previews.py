"""What a change is going to do, for the person who has to approve it."""

from django.contrib.auth import get_user_model
from django.utils.formats import date_format
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounting.models import Contact
from assistant.models import Note, Problem
from assistant.moneybird_previews import PREVIEWS
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.location import Location
from inventory.models.status_type import get_status_labels
from mcp_server.tools.base import (
    TOOLS,
    check_permission,
    check_value,
    read_current,
)
from tickets.models import TicketType

LABELS = {
    "affiliate_name": gettext_lazy("Received from"),
    "assets": gettext_lazy("Instruments"),
    "assigned_to": gettext_lazy("Assigned to"),
    "category": gettext_lazy("Category"),
    "closed": gettext_lazy("Closed"),
    "collection": gettext_lazy("Collection"),
    "comments": gettext_lazy("Comments"),
    "contact": gettext_lazy("Customer"),
    "date": gettext_lazy("Date"),
    "date_due": gettext_lazy("Postponed until"),
    "date_received": gettext_lazy("Date received"),
    "description": gettext_lazy("Description"),
    "instrument_numbers": gettext_lazy("Instrument numbers"),
    "is_margin_asset": gettext_lazy("Margin asset"),
    "kind": gettext_lazy("Kind"),
    "listing_price": gettext_lazy("Price"),
    "location": gettext_lazy("Location"),
    "location_nr": gettext_lazy("Location number"),
    "moneybird_id": gettext_lazy("Moneybird ID"),
    "name": gettext_lazy("Number"),
    "note": gettext_lazy("Existing note"),
    "owner_name": gettext_lazy("Owner"),
    "problem": gettext_lazy("Problem"),
    "purchase_value_asset": gettext_lazy("Purchase value"),
    "remark": gettext_lazy("Remark"),
    "rental_price": gettext_lazy("Rental price"),
    "size": gettext_lazy("Size"),
    "start_date": gettext_lazy("Purchase date"),
    "status": gettext_lazy("Status"),
    "text": gettext_lazy("Text"),
    "ticket_type": gettext_lazy("Type"),
}
MODELS = {
    "assigned_to": get_user_model(),
    "category": Category,
    "collection": Collection,
    "contact": Contact,
    "location": Location,
    "note": Note,
    "problem": Problem,
    "size": Size,
    "ticket_type": TicketType,
}
CURRENT_NAMES = {"ticket_type": "type"}
SUBJECTS = ("number", "id")


def show(name, value):
    """A value in the way in which people know it."""
    if isinstance(value, bool):
        return _("yes") if value else _("no")
    if value in (None, "", []):
        return "–"
    if isinstance(value, list):
        return ", ".join(map(str, value))
    if isinstance(value, dict):
        return str(value.get("name", value))
    if name in MODELS and isinstance(value, int):
        found = MODELS[name].objects.filter(pk=value).first()
        return str(found) if found else f"#{value} (?)"
    if name == "status":
        return str(get_status_labels().get(value, value))
    if "date" in name:
        try:
            value = parse_date(str(value)) or value
            return date_format(value, "j F Y")
        except (AttributeError, ValueError):
            return str(value)
    return str(value)


def describe_subject(arguments, before):
    if "number" in arguments:
        details = [before.get("category"), before.get("description")]
        return " · ".join([before["number"], *filter(None, details)])
    if "id" in arguments:
        contact = show("contact", before.get("contact"))
        text = (before.get("description") or "").strip()[:120]
        return " · ".join([_("Ticket") + f" {before['id']}", contact, text])
    return ""


def get_rows(arguments, before):
    for name, value in arguments.items():
        if name in SUBJECTS or name == "properties":
            continue
        row = {"label": str(LABELS.get(name, name)), "new": show(name, value)}
        current = CURRENT_NAMES.get(name, name)
        if current in before:
            row["old"] = show(name, before[current])
        yield row
    for slug, value in (arguments.get("properties") or {}).items():
        old = (before.get("properties") or {}).get(slug)
        yield {"label": slug, "old": show(slug, old), "new": show(slug, value)}


def find_event(arguments, before):
    """What is going to be deleted from the timeline."""
    for event in before["timeline"]:
        if (event["kind"], event["id"]) == (arguments["kind"], arguments["id"]):
            text = event.get("remark") or event.get("comments") or ""
            status = show("status", event["status"]) if event.get("status") else ""
            return " · ".join(filter(None, [show("date", event["date"]), status, text]))
    return "?"


def make_preview(name, arguments, user):
    """
    The subject and the old and new values of a change.

    Raises an error if the arguments are wrong, so that nobody has to look at that.
    """
    tool = TOOLS[name]
    check_permission(tool, user)
    check_value("arguments", arguments, tool.definition["inputSchema"])
    if name in PREVIEWS:
        return {"subject": "", "url": ""} | PREVIEWS[name](**arguments)
    before = read_current(arguments) or {}
    if name == "delete_from_timeline":
        rows = [{"label": _("Delete"), "new": find_event(arguments, before)}]
    else:
        rows = list(get_rows(arguments, before))
    return {
        "subject": describe_subject(arguments, before) if before else "",
        "url": before.get("url", ""),
        "rows": rows,
    }
