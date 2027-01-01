"""Finding contacts that are on Moneybird twice, and archiving them."""

from collections import defaultdict

from django.db.models import Q
from django.utils import timezone

from accounting.models import Contact
from mcp_server.tools.base import ToolError, tool
from mcp_server.tools.invoices import (
    PERMISSION,
    get_contact_or_error,
    join_filters,
    read_moneybird,
)
from mcp_server.tools.moneybird_changes import CHANGE, CONTACT, change_moneybird

MAX_GROUPS = 25
MAX_IDS = 100
UNFINISHED_STATES = (
    "draft",
    "open",
    "scheduled",
    "pending_payment",
    "late",
    "reminded",
)


def get_keys(contact):
    digits = "".join(filter(str.isdigit, contact.phone or ""))
    return {
        "name": str(contact).strip().lower(),
        "email": (contact.email or "").strip().lower(),
        "phone": digits[-9:] if len(digits) >= 9 else "",
    }


def get_running_subscriptions(contact):
    today = timezone.localdate()
    return contact.subscriptions.filter(Q(end_date=None) | Q(end_date__gte=today))


def find_groups():
    """Sets of contacts, with what is the same."""
    contacts = {c.pk: c for c in Contact.objects.exclude(moneybird_id=None)}
    found = defaultdict(set)
    for pk, contact in contacts.items():
        for name, value in get_keys(contact).items():
            if value:
                found[name, value].add(pk)
    groups = defaultdict(list)
    for (name, _value), pks in found.items():
        if len(pks) > 1:
            groups[frozenset(pks)].append(name)
    return [
        ([contacts[pk] for pk in sorted(pks)], same) for pks, same in groups.items()
    ]


def get_archived(contacts):
    """The ids on Moneybird of the contacts that are already archived."""
    ids = sorted({str(contact.moneybird_id) for contact in contacts})
    archived = set()
    for start in range(0, len(ids), MAX_IDS):
        data = change_moneybird(
            "post",
            "contacts/synchronization",
            {"ids": ids[start : start + MAX_IDS]},
        )
        archived |= {int(item["id"]) for item in data if item.get("archived")}
    return archived


@tool(
    "Find double contacts",
    {"contact": CONTACT | {"description": "Only doubles of this one"}},
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def find_double_contacts(contact=None):
    """
    Find contacts with the same name, email or phone. Family members can share an email
    or phone, so that does not prove that they are the same. Merging keeps the invoices
    together, and is only possible on Moneybird: open a contact there, and choose Extra.
    The mandate of the contact that is not kept is lost, so keep the one with a mandate.
    """
    groups = find_groups()
    if contact is not None:
        groups = [g for g in groups if contact in [found.pk for found in g[0]]]
    groups.sort(key=lambda group: -len(group[1]))
    archived = get_archived(c for contacts, _same in groups for c in contacts)
    result = []
    for contacts, same in groups:
        contacts = [c for c in contacts if c.moneybird_id not in archived]
        if len(contacts) > 1:
            result.append((contacts, same))
    return {
        "count": len(result),
        "groups": [
            {
                "same": same,
                "contacts": [
                    {
                        "id": found.pk,
                        "name": str(found),
                        "city": found.city,
                        "email": found.email,
                        "has_mandate": found.has_mandate,
                        "running_subscriptions": get_running_subscriptions(
                            found
                        ).count(),
                        "is_used_in_landolfio": found.is_used,
                        "url": found.moneybird_url,
                    }
                    for found in contacts
                ],
            }
            for contacts, same in result[:MAX_GROUPS]
        ],
    }


def prepare_archive(contact):
    contact = get_contact_or_error(contact)
    if read_moneybird(contact.get_moneybird_path()).get("archived"):
        raise ToolError("This contact is already archived.")
    if get_running_subscriptions(contact).exists():
        raise ToolError("This contact still has a running subscription.")
    filters = {
        "contact_id": contact.moneybird_id,
        "state": "|".join(UNFINISHED_STATES),
    }
    invoices = {"filter": join_filters(filters), "per_page": 1}
    if read_moneybird("sales_invoices", invoices):
        raise ToolError("This contact still has a draft or an unpaid invoice.")
    return contact


@tool(
    "Archive contact",
    {"contact": CONTACT},
    ["contact"],
    destructiveHint=True,
    **CHANGE,
)
def archive_contact(contact):
    """
    Archive a contact on Moneybird that is not used anymore. Nothing is deleted, and it
    stays in Landolfio. For a double contact with invoices, merging is better.
    """
    contact = prepare_archive(contact)
    change_moneybird("patch", f"{contact.get_moneybird_path()}/archive")
    return {"id": contact.pk, "is_archived": True}
