"""What Claude can look up about one customer, and the notes and contracts there."""

from django.db.models import Sum

from accounting.models import Invoice
from mcp_server.tools.assets import search_assets
from mcp_server.tools.base import ToolError, tool
from mcp_server.tools.invoices import (
    PAGE_SIZE,
    PERMISSION,
    describe_notes,
    get_contact_name,
    get_contact_or_error,
    join_filters,
    read_moneybird,
    search_invoices,
    search_subscriptions,
)
from mcp_server.tools.moneybird_changes import (
    CHANGE,
    CONTACT,
    MONEYBIRD_ID,
    change_moneybird,
    check_id,
    describe_contact,
)
from mcp_server.tools.tickets import summarize_ticket
from moneybird.settings import settings
from tickets.models import Ticket

MAX_TICKETS = 25
NOTE_PATHS = {
    "sales_invoice": "sales_invoices",
    "contract": "estimates",
    "purchase_invoice": "documents/purchase_invoices",
    "receipt": "documents/receipts",
}


def summarize_contract(data):
    administration = settings.MONEYBIRD_ADMINISTRATION_ID
    return {
        "id": data["id"],
        "number": data.get("estimate_id"),
        "contact": get_contact_name(data),
        "reference": data.get("reference"),
        "lines": [line.get("description") for line in data.get("details") or []],
        "state": data.get("state"),
        "date": data.get("estimate_date"),
        "sent_at": data.get("sent_at"),
        "accepted_at": data.get("accepted_at"),
        "rejected_at": data.get("rejected_at"),
        "url": f"https://moneybird.com/{administration}/estimates/{data['id']}",
    }


@tool(
    "Search contracts",
    {"contact": CONTACT, "page": {"type": "integer"}},
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def search_contracts(contact=None, page=1):
    """
    Find rental contracts, which are estimates (offertes) on Moneybird, 25 on a page,
    with when they were sent and accepted. Without a contact, those of everybody.
    """
    filters = {"state": "all"}
    if contact is not None:
        filters["contact_id"] = get_contact_or_error(contact).moneybird_id
    params = {
        "filter": join_filters(filters),
        "per_page": PAGE_SIZE,
        "page": max(page, 1),
    }
    contracts = read_moneybird("estimates", params)
    return {
        "page": max(page, 1),
        "is_full": len(contracts) == PAGE_SIZE,
        "contracts": [summarize_contract(contract) for contract in contracts],
    }


@tool(
    "View contract",
    {"contract": MONEYBIRD_ID | {"description": "Id from search_contracts"}},
    ["contract"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def get_contract(contract):
    """The text, lines and notes of a rental contract (offerte) on Moneybird."""
    data = read_moneybird(f"estimates/{check_id(contract)}")
    return summarize_contract(data) | {
        "total_incl_tax": data.get("total_price_incl_tax"),
        "language": data.get("language"),
        "text_before_lines": data.get("pre_text"),
        "lines": [
            {name: line.get(name) for name in ("description", "amount", "price")}
            for line in data.get("details") or []
        ],
        "text_after_lines": data.get("post_text"),
        "attachments": [
            attachment.get("filename") for attachment in data.get("attachments") or []
        ],
        "notes": describe_notes(data),
    }


def look_up(function, contact):
    """A part that cannot be read does not hide the rest."""
    try:
        return function(contact=contact)
    except ToolError as e:
        return {"error": str(e)}


def find_notes(contact):
    contact = get_contact_or_error(contact)
    return describe_notes(read_moneybird(contact.get_moneybird_path()))


@tool(
    "View customer",
    {"contact": CONTACT},
    ["contact"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def get_customer(contact):
    """
    Everything about one customer together: details, notes, assets that the customer has
    now, assets with the last name anywhere in their timeline, such as earlier ones,
    tickets, subscriptions, contracts, the newest invoices and the deposit. Start
    with this for a question about a customer, instead of looking up each part. The
    deposit is what was charged minus what was returned on invoices, as of last night.
    Each sent invoice with a deposit has what is not paid yet. For a return, that is what
    was not paid out or settled yet. Drafts are only in the invoices.
    """
    found = get_contact_or_error(contact)
    deposits = Invoice.objects.filter(contact_moneybird_id=found.moneybird_id).exclude(
        deposit=0
    )
    tickets = Ticket.objects.filter(contact=found).order_by("closed", "-date_created")
    return describe_contact(found) | {
        "notes": look_up(find_notes, contact),
        "assets": search_assets(contact=contact),
        "assets_with_this_name": search_assets(
            query=found.last_name or found.company_name or str(found)
        ),
        "tickets": [summarize_ticket(ticket) for ticket in tickets[:MAX_TICKETS]],
        "subscriptions": search_subscriptions(contact=contact),
        "contracts": look_up(search_contracts, contact),
        "invoices": look_up(search_invoices, contact),
        "deposit_on_invoices": deposits.aggregate(total=Sum("deposit"))["total"] or 0,
        "invoices_with_deposit": [
            {
                "id": str(invoice.moneybird_id),
                "date": invoice.date,
                "deposit": invoice.deposit,
                "unpaid": invoice.unpaid,
            }
            for invoice in deposits
        ],
    }


def prepare_note(text, contact=None, kind=None, document=None):
    """Where the note belongs, and what is there now."""
    if not text.strip():
        raise ToolError("Give the text of the note.")
    if contact is not None:
        if kind or document:
            raise ToolError("Give a contact or a document, not both.")
        path = get_contact_or_error(contact).get_moneybird_path()
    elif kind and document:
        path = f"{NOTE_PATHS[kind]}/{check_id(document)}"
    else:
        raise ToolError("Give a contact, or a kind and a document.")
    return path, read_moneybird(path)


@tool(
    "Add note on Moneybird",
    {
        "text": {"type": "string"},
        "contact": CONTACT,
        "kind": {"type": "string", "enum": list(NOTE_PATHS)},
        "document": MONEYBIRD_ID
        | {"description": "Id of the invoice, contract or purchase of this kind"},
    },
    ["text"],
    **CHANGE,
)
def add_moneybird_note(text, **target):
    """
    Add a note for colleagues to a contact, invoice, contract or purchase on Moneybird.
    The customer does not see it. For something about an instrument, use add_remark.
    """
    path, _data = prepare_note(text, **target)
    change_moneybird("post", f"{path}/notes", {"note": {"note": text}})
    return {"is_added": True, "text": text}
