"""What Claude can look up about sales invoices and subscriptions on Moneybird."""

from urllib.parse import quote

from django.db.models import Q
from django.utils import timezone

from accounting.models import Contact, Subscription
from mcp_server.tools.base import ToolError, tool
from moneybird.administration import (
    Administration,
    MoneybirdNotConfiguredError,
    get_moneybird_administration,
)
from moneybird.settings import settings

PAGE_SIZE = 25
INVOICES_PAGE_SIZE = 100
PERMISSION = "assistant.use_assistant"
STATES = (
    "draft",
    "open",
    "scheduled",
    "pending_payment",
    "late",
    "reminded",
    "paid",
    "uncollectible",
)


def read_moneybird(path, params=None):
    try:
        return get_moneybird_administration().get(path, params=params)
    except MoneybirdNotConfiguredError as e:
        raise ToolError("Moneybird is not configured here.") from e
    except Administration.NotFound as e:
        raise ToolError("This does not exist on Moneybird.") from e
    except Administration.Unauthorized as e:
        raise ToolError("Landolfio has no access to this on Moneybird.") from e
    except Administration.Error as e:
        raise ToolError(f"Moneybird gave an error: {e}") from e


def find_by_name(name, names, kind):
    """The id of the only one with this name, or else with this in its name."""
    found = {pk: n for pk, n in names.items() if name.lower() in n.lower()}
    exact = [pk for pk, n in found.items() if n.lower() == name.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(found) == 1:
        return next(iter(found))
    if not found:
        raise ToolError(f"There is no {kind} with the name {name}.")
    options = ", ".join(sorted(set(found.values()))[:30])
    raise ToolError(f"The {kind} {name} is not clear. Choose one of: {options}.")


def find_all_by_name(name, names, kind):
    """The ids of all with this in their name, or only the one with exactly this name."""
    found = {pk: n for pk, n in names.items() if name.lower() in n.lower()}
    exact = [pk for pk, n in found.items() if n.lower() == name.lower()]
    if not found:
        raise ToolError(f"There is no {kind} with the name {name}.")
    return exact or list(found)


def get_ledger_accounts():
    accounts = read_moneybird("ledger_accounts")
    return {account["id"]: account["name"] for account in accounts}


def find_ledger_account(name, accounts):
    return find_by_name(name, accounts, "ledger account")


def describe_line(line, accounts):
    return {
        "id": line.get("id"),
        "description": line.get("description"),
        "amount": line.get("amount"),
        "price": line.get("price"),
        "period": line.get("period"),
        "ledger_account": accounts.get(line.get("ledger_account_id")),
    }


def join_filters(filters):
    for value in filters.values():
        if "," in str(value) or ":" in str(value):
            raise ToolError("This is not a valid filter.")
    return ",".join(f"{key}:{value}" for key, value in filters.items()) or "state:all"


def get_contact_or_error(pk):
    contact = Contact.objects.filter(pk=pk).first()
    if contact is None:
        raise ToolError("There is no contact with this id.")
    if not contact.moneybird_id:
        raise ToolError("This contact is not on Moneybird.")
    return contact


def get_user_names():
    try:
        users = read_moneybird(
            "users",
            {
                "include_inactive": "true",
                "include_accountants": "true",
                "include_api_users": "true",
            },
        )
    except ToolError:
        return {}
    return {user["id"]: user["name"] for user in users}


def describe_notes(data):
    """The notes and to-dos of colleagues, without the signals of Moneybird itself."""
    notes = [note for note in data.get("notes") or [] if note.get("note")]
    names = get_user_names() if notes else {}
    return [
        {
            "text": note["note"],
            "by": names.get(note.get("user_id"), "unknown"),
            "at": note.get("created_at"),
            "is_todo": note.get("todo") in (True, "true"),
            "completed_at": note.get("completed_at"),
        }
        for note in notes
    ]


def get_contact_name(data):
    contact = data.get("contact") or {}
    names = [contact.get("firstname"), contact.get("lastname")]
    return contact.get("company_name") or " ".join(filter(None, names))


def summarize_lines(data):
    return [
        " · ".join(filter(None, [line.get("description"), line.get("price")]))
        for line in data.get("details") or []
    ]


def summarize_invoice(data):
    administration = settings.MONEYBIRD_ADMINISTRATION_ID
    return {
        "id": data["id"],
        "number": data.get("invoice_id"),
        "contact": get_contact_name(data),
        "reference": data.get("reference"),
        "state": data.get("state"),
        "date": data.get("invoice_date"),
        "due_date": data.get("due_date"),
        "total_incl_tax": data.get("total_price_incl_tax"),
        "unpaid": data.get("total_unpaid"),
        "is_paused": bool(data.get("paused")),
        "is_from_subscription": bool(data.get("recurring_sales_invoice_id")),
        "url": f"https://moneybird.com/{administration}/sales_invoices/{data['id']}",
    }


@tool(
    "Search invoices",
    {
        "contact": {"type": "integer", "description": "Id from search_contacts"},
        "states": {"type": "array", "items": {"type": "string", "enum": list(STATES)}},
        "period": {
            "type": "string",
            "description": "By the invoice date, such as this_month, prev_month, "
            "this_quarter, this_year, prev_year or 20260101..20260331. All dates if it "
            "is not given",
        },
        "invoice_number": {
            "type": "string",
            "description": "Only the invoice with exactly this number, such as 2026-0123",
        },
        "page": {"type": "integer"},
    },
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def search_invoices(contact=None, states=(), period=None, invoice_number=None, page=1):
    """
    Find sales invoices on Moneybird, 100 on a page, with the newest first. Drafts
    without a date come before those. When a page is full, there can be more on the next
    page. Those of one contact also have their lines.
    """
    if invoice_number:
        path = f"sales_invoices/find_by_invoice_id/{quote(invoice_number, safe='')}"
        return {"invoices": [summarize_invoice(read_moneybird(path))]}
    filters = {}
    if contact is not None:
        filters["contact_id"] = get_contact_or_error(contact).moneybird_id
    if states:
        filters["state"] = "|".join(states)
    if period:
        filters["period"] = period
    invoices = read_moneybird(
        "sales_invoices",
        {
            "filter": join_filters(filters),
            "per_page": INVOICES_PAGE_SIZE,
            "page": max(page, 1),
        },
    )
    return {
        "page": max(page, 1),
        "is_full": len(invoices) == INVOICES_PAGE_SIZE,
        "invoices": [
            summarize_invoice(invoice)
            | ({} if contact is None else {"lines": summarize_lines(invoice)})
            for invoice in invoices
        ],
    }


@tool(
    "View invoice",
    {
        "invoice": {
            "type": "string",
            "pattern": "^[0-9]+$",
            "description": "The id from search_invoices, not the number",
        }
    },
    ["invoice"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def get_invoice(invoice):
    """
    The lines, payments and notes of one sales invoice on Moneybird, when it was sent and
    how many reminders. Everybody who has the customer_url can see the invoice.
    """
    if not invoice.isdecimal():
        raise ToolError("Use the id from search_invoices.")
    data = read_moneybird(f"sales_invoices/{invoice}")
    accounts = get_ledger_accounts()
    return summarize_invoice(data) | {
        "sent_at": data.get("sent_at"),
        "reminder_count": data.get("reminder_count"),
        "customer_url": data.get("url"),
        "prices_are_incl_tax": data.get("prices_are_incl_tax"),
        "is_credit_invoice_for": data.get("original_sales_invoice_id"),
        "lines": [describe_line(line, accounts) for line in data.get("details") or []],
        "payments": [
            {"date": payment.get("payment_date"), "price": payment.get("price")}
            for payment in data.get("payments") or []
        ],
        "notes": describe_notes(data),
    }


@tool(
    "Search subscriptions",
    {
        "contact": {"type": "integer", "description": "Id from search_contacts"},
        "query": {"type": "string", "description": "A part of the reference"},
        "running": {"type": "boolean", "description": "Only running ones"},
        "page": {"type": "integer"},
    },
    permission=PERMISSION,
    readOnlyHint=True,
)
def search_subscriptions(contact=None, query="", running=False, page=1):
    """
    Find rental subscriptions, 25 on a page. The reference has the numbers of the assets.
    This is our copy of Moneybird, which is complete for running subscriptions.
    """
    subscriptions = Subscription.objects.filter(reference__icontains=query)
    if contact is not None:
        subscriptions = subscriptions.filter(contact=contact)
    if running:
        today = timezone.localdate()
        subscriptions = subscriptions.filter(
            Q(end_date=None) | Q(end_date__gte=today), start_date__lte=today
        )
    start = (max(page, 1) - 1) * PAGE_SIZE
    found = subscriptions.select_related("contact").prefetch_related("assets__asset")
    return {
        "count": subscriptions.count(),
        "page": max(page, 1),
        "subscriptions": [
            {
                "id": item.pk,
                "contact": item.contact_id
                and {"id": item.contact_id, "name": str(item.contact)},
                "reference": item.reference,
                "assets": [link.asset.name for link in item.assets.all()],
                "start_date": item.start_date,
                "end_date": item.end_date,
                "cancelled_at": item.cancelled_at,
                "url": item.moneybird_url,
            }
            for item in found[start : start + PAGE_SIZE]
        ],
    }
