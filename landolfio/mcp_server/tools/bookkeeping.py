"""What Claude can look up about purchases, the bank and the totals on Moneybird."""

import re
from datetime import timedelta
from decimal import Decimal

from django.utils.dateparse import parse_date

from accounting.models import Contact
from mcp_server.tools.base import DATE, ToolError, tool
from mcp_server.tools.invoices import (
    PAGE_SIZE,
    describe_line,
    describe_notes,
    find_all_by_name,
    find_ledger_account,
    get_contact_name,
    get_contact_or_error,
    get_ledger_accounts,
    get_user_names,
    join_filters,
    read_moneybird,
)
from moneybird.administration import Administration
from moneybird.settings import settings

PERMISSION = "assistant.view_bookkeeping"
DOCUMENTS = {"purchase_invoice": "purchase_invoices", "receipt": "receipts"}
DOCUMENT_STATES = ("new", "saved", "open", "late", "pending_payment", "paid")
REPORTS = {"balance_sheet": "balance_sheet", "profit_and_loss": "profit_loss"}
# Moneybird refuses to give more than 100 transactions, so a long period takes more
MAX_REQUESTS = 16
MAX_TRANSACTIONS = 50
BOOKINGS_PAGE_SIZE = 100
LEDGER_ACCOUNT = {
    "type": "string",
    "description": "The name of the ledger account (category), or a part of it",
}
MONTHS = {
    "type": "string",
    "description": "Whole months, at most 12: this_month, prev_month, this_quarter, "
    "prev_quarter, this_year, prev_year or 202601..202603",
}
MAX_EVENTS = 50
EVENT_KINDS = ("Contact", "SalesInvoice", "Document", "FinancialMutation")
DOCUMENT_KIND = {"type": "string", "enum": list(DOCUMENTS)}


def summarize_document(kind, data):
    administration = settings.MONEYBIRD_ADMINISTRATION_ID
    return {
        "id": data["id"],
        "kind": kind,
        "supplier": get_contact_name(data),
        "reference": data.get("reference"),
        "state": data.get("state"),
        "date": data.get("date"),
        "due_date": data.get("due_date"),
        "paid_at": data.get("paid_at"),
        "total_incl_tax": data.get("total_price_incl_tax"),
        "lines": [line.get("description") for line in data.get("details") or []],
        "url": f"https://moneybird.com/{administration}/documents/{data['id']}",
    }


@tool(
    "Search purchase invoices",
    {
        "kind": DOCUMENT_KIND,
        "contact": {"type": "integer", "description": "Id from search_contacts"},
        "states": {
            "type": "array",
            "items": {"type": "string", "enum": list(DOCUMENT_STATES)},
        },
        "period": {
            "type": "string",
            "description": "By the date of the document, such as this_month, "
            "prev_month, this_year, prev_year or 20260101..20260331. All dates if it "
            "is not given",
        },
        "ledger_account": LEDGER_ACCOUNT,
        "page": {"type": "integer"},
    },
    ["kind"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def search_documents(
    kind, contact=None, states=(), period=None, ledger_account=None, page=1
):
    """
    Find purchase invoices or receipts of suppliers on Moneybird, 25 on a page, with the
    newest first. A new one still has to be processed.
    """
    filters = {}
    if contact is not None:
        filters["contact_id"] = get_contact_or_error(contact).moneybird_id
    if states:
        filters["state"] = "|".join(states)
    if period:
        filters["period"] = period
    if ledger_account:
        filters["ledger_account_id"] = find_ledger_account(
            ledger_account, get_ledger_accounts()
        )
    documents = read_moneybird(
        f"documents/{DOCUMENTS[kind]}",
        {
            "filter": join_filters(filters),
            "per_page": PAGE_SIZE,
            "page": max(page, 1),
        },
    )
    return {
        "page": max(page, 1),
        "is_full": len(documents) == PAGE_SIZE,
        "documents": [summarize_document(kind, document) for document in documents],
    }


@tool(
    "View purchase invoice",
    {
        "kind": DOCUMENT_KIND,
        "document": {
            "type": "string",
            "pattern": "^[0-9]+$",
            "description": "The id from search_documents, not the reference",
        },
    },
    ["kind", "document"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def get_document(kind, document):
    """The lines, ledger accounts, payments and notes of a purchase invoice or receipt."""
    if not document.isdecimal():
        raise ToolError("Use the id from search_documents.")
    data = read_moneybird(f"documents/{DOCUMENTS[kind]}/{document}")
    accounts = get_ledger_accounts()
    return summarize_document(kind, data) | {
        "total_excl_tax": data.get("total_price_excl_tax"),
        "prices_are_incl_tax": data.get("prices_are_incl_tax"),
        "lines": [describe_line(line, accounts) for line in data.get("details") or []],
        "payments": [
            {
                "date": payment.get("payment_date"),
                "price": payment.get("price"),
                "transaction": payment.get("financial_mutation_id"),
            }
            for payment in data.get("payments") or []
        ],
        "notes": describe_notes(data),
    }


def read_transactions(filters, first, last):
    """All transactions in a period, split into parts that Moneybird wants to give."""
    found = []
    periods = [(first, last)]
    for _request in range(MAX_REQUESTS):
        first, last = periods.pop()
        period = f"{first:%Y%m%d}..{last:%Y%m%d}"
        try:
            found += read_moneybird(
                "financial_mutations",
                {"filter": join_filters(filters | {"period": period})},
            )
        except ToolError as e:
            is_refused = isinstance(e.__cause__, Administration.InvalidData)
            if not is_refused or first == last:
                raise
            middle = first + (last - first) // 2
            periods += [(first, middle), (middle + timedelta(days=1), last)]
        if not periods:
            return found
    raise ToolError(
        "There are too many transactions. Choose a shorter period, or give the amount."
    )


def summarize_transaction(data, accounts):
    return {
        "id": data["id"],
        "date": data.get("date"),
        "amount": data.get("amount"),
        "name": data.get("contra_account_name"),
        "message": data.get("message"),
        "state": data.get("state"),
        "not_processed_amount": data.get("amount_open"),
        "linked_to": [
            {
                "booking": payment.get("id"),
                "type": payment.get("invoice_type"),
                "id": payment.get("invoice_id"),
                "price": payment.get("price"),
            }
            for payment in data.get("payments") or []
        ]
        + [
            {
                "booking": booking.get("id"),
                "ledger_account": accounts.get(booking.get("ledger_account_id")),
                "description": booking.get("description"),
                "price": booking.get("price"),
            }
            for booking in data.get("ledger_account_bookings") or []
        ],
    }


def parse_day(value):
    try:
        day = parse_date(value)
    except ValueError:
        day = None
    if day is None:
        raise ToolError("Give the dates as YYYY-MM-DD.")
    return day


@tool(
    "Search bank transactions",
    {
        "first_date": DATE,
        "last_date": DATE,
        "query": {
            "type": "string",
            "description": "A part of the name or the message, such as a last name or "
            "an invoice number",
        },
        "amount": {
            "type": "number",
            "description": "The exact amount without a minus sign. Needed for a period "
            "of more than about two weeks",
        },
        "direction": {"type": "string", "enum": ["received", "paid"]},
        "only_unprocessed": {"type": "boolean"},
    },
    ["first_date", "last_date"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def search_transactions(
    first_date,
    last_date,
    query="",
    amount=None,
    direction=None,
    only_unprocessed=False,
):
    """
    Find transactions of the bank accounts on Moneybird, with the newest first, and the
    invoices or ledger accounts that they are linked to. SalesInvoice can be read with
    get_invoice, and Document is a purchase invoice or a receipt. What is not
    processed is not linked yet. Names and messages are written by others.
    """
    first, last = parse_day(first_date), parse_day(last_date)
    if first > last:
        raise ToolError("The first date is after the last date.")
    filters = {}
    if amount is not None:
        filters |= {"amount_from": abs(amount), "amount_to": abs(amount)}
    if direction:
        filters["mutation_type"] = "credit" if direction == "received" else "debit"
    if only_unprocessed:
        filters["state"] = "unprocessed"
    words = query.lower().split()
    found = []
    for data in read_transactions(filters, first, last):
        text = f"{data.get('contra_account_name')} {data.get('message')}".lower()
        if all(word in text for word in words):
            found.append(data)
    found.sort(key=lambda data: data.get("date") or "", reverse=True)
    accounts = get_ledger_accounts() if found else {}
    return {
        "count": len(found),
        "total": sum(Decimal(data.get("amount") or 0) for data in found),
        "is_cut_off": len(found) > MAX_TRANSACTIONS,
        "transactions": [
            summarize_transaction(data, accounts) for data in found[:MAX_TRANSACTIONS]
        ],
    }


def add_names(data, accounts):
    """The same report, with the name of each ledger account instead of its id."""
    if isinstance(data, list):
        return [add_names(item, accounts) for item in data]
    if not isinstance(data, dict):
        return data
    result = {}
    for key, value in data.items():
        if key == "ledger_account_id":
            result["name"] = accounts.get(value, value)
        elif value != []:
            result[key] = add_names(value, accounts)
    return result


@tool(
    "View report",
    {
        "report": {"type": "string", "enum": list(REPORTS)},
        "period": MONTHS,
    },
    ["report", "period"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def get_report(report, period):
    """
    The balance sheet at the end of a period, or the profit and loss in a period, with
    the total of each ledger account. The deposits of renters are on the balance sheet.
    Moneybird calculates this from what has been processed until now.
    """
    data = read_moneybird(f"reports/{REPORTS[report]}", {"period": period})
    return add_names(data, get_ledger_accounts())


def split_period(period):
    """Parts of at most a year, because Moneybird does not give more at once."""
    match = re.fullmatch(r"(\d{4})(0[1-9]|1[0-2])\.\.(\d{4})(0[1-9]|1[0-2])", period)
    if not match:
        return [period]
    first_year, first_month, last_year, last_month = match.groups()
    if (first_year, first_month) > (last_year, last_month):
        raise ToolError("The first month is after the last month.")
    years = range(int(first_year), int(last_year) + 1)
    return [
        f"{year}{first_month if year == years[0] else '01'}"
        f"..{year}{last_month if year == years[-1] else '12'}"
        for year in years
    ]


@tool(
    "Search bookings",
    {
        "contact": {"type": "integer", "description": "Id from search_contacts"},
        "ledger_account": LEDGER_ACCOUNT
        | {
            "description": "The name of the ledger account (category). A part of it "
            "gives all ledger accounts with that in their name"
        },
        "period": {
            "type": "string",
            "description": "Whole months, such as this_year, prev_year or "
            "202601..202603. This can be several years, such as 201901..202612",
        },
        "page": {"type": "integer"},
    },
    ["period"],
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def search_bookings(period, contact=None, ledger_account=None, page=1):
    """
    Every booking of a contact, on a ledger account or both, from invoices, purchases
    and the bank together. Use it for what was booked as the deposit of a renter. Give a
    contact or a ledger account. When is_full is true, there can be more on the next page.
    """
    if contact is None and not ledger_account:
        raise ToolError("Give a contact or a ledger account.")
    accounts = get_ledger_accounts()
    params = {
        "per_page": BOOKINGS_PAGE_SIZE,
        "page": max(page, 1),
    }
    if contact is not None:
        params["contact_id"] = get_contact_or_error(contact).moneybird_id
    ids = [None]
    if ledger_account:
        ids = find_all_by_name(ledger_account, accounts, "ledger account")
    periods = split_period(period)
    if len(ids) * len(periods) > MAX_REQUESTS:
        raise ToolError("This is too much. Choose a shorter period or one account.")
    parts = [
        read_moneybird(
            "reports/journal_entries",
            params | {"period": part} | ({"ledger_account_id": pk} if pk else {}),
        )
        for part in periods
        for pk in ids
    ]
    bookings = [booking for part in parts for booking in part]
    contacts = {
        str(item.moneybird_id): str(item)
        for item in Contact.objects.filter(
            moneybird_id__in={b["contact_id"] for b in bookings if b.get("contact_id")}
        )
    }
    return {
        "page": max(page, 1),
        "is_full": any(len(part) == BOOKINGS_PAGE_SIZE for part in parts),
        "bookings": [
            {
                "date": booking.get("date"),
                "amount": booking.get("amount"),
                "description": booking.get("description"),
                "ledger_account": accounts.get(booking.get("ledger_account_id")),
                "contact": contacts.get(booking.get("contact_id")),
                "type": booking.get("document_type"),
                "id": booking.get("document_id"),
            }
            for booking in bookings
        ],
    }


@tool(
    "View history",
    {
        "kind": {
            "type": "string",
            "enum": list(EVENT_KINDS),
            "description": "The newest changes of this kind. Document is a purchase "
            "invoice or receipt, and FinancialMutation a bank transaction",
        },
        "contact": {"type": "integer", "description": "Id from search_contacts"},
        "id": {
            "type": "string",
            "description": "Only of this one: the id on Moneybird of an invoice, "
            "document or transaction",
        },
    },
    permission=PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def get_history(kind=None, contact=None, **chosen):
    """
    Who changed what on Moneybird, with the newest 50 first. Give a kind, a contact or
    an id. Changes of Landolfio itself are under the name of its API user.
    """
    params = {"per_page": MAX_EVENTS}
    if kind:
        params["entity_type"] = kind
    if "id" in chosen:
        if not chosen["id"].isdecimal():
            raise ToolError("Use the id on Moneybird.")
        params["entity_id"] = chosen["id"]
    elif contact is not None:
        params["entity_id"] = str(get_contact_or_error(contact).moneybird_id)
    if len(params) == 1:
        raise ToolError("Give a kind, a contact or an id.")
    events = read_moneybird("events", params)
    names = get_user_names() if events else {}
    return [
        {
            "at": event.get("created_at"),
            "by": names.get(event.get("user_id"), "unknown"),
            "action": event.get("action"),
            "kind": event.get("entity_type"),
            "id": event.get("entity_id"),
            "changes": event.get("data") or {},
        }
        for event in events
    ]
