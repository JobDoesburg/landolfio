"""
What Claude can change on Moneybird: contacts, mandates, products, subscriptions,
drafts and purchases.

Each `prepare_` function checks a change and collects what is there now, so that it can
also be shown before somebody approves it.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone
from django_countries import countries

from accounting.models import Contact, Subscription
from accounting.models.contact import MONEYBIRD_FIELDS
from accounting.models.subscription import SubscriptionResourceType
from mcp_server.tools.base import DATE, ToolError, tool
from mcp_server.tools.bookkeeping import (
    DOCUMENT_KIND,
    DOCUMENTS,
    parse_day,
    summarize_document,
)
from mcp_server.tools.invoices import (
    PERMISSION as USE_PERMISSION,
)
from mcp_server.tools.invoices import (
    describe_line,
    find_by_name,
    find_ledger_account,
    get_contact_or_error,
    get_ledger_accounts,
    read_moneybird,
    summarize_invoice,
)
from moneybird.administration import (
    Administration,
    MoneybirdNotConfiguredError,
    get_moneybird_administration,
)

PERMISSION = "assistant.change_moneybird"
CHANGE = {"permission": PERMISSION, "openWorldHint": True}
CONTACT = {"type": "integer", "description": "Id from search_contacts"}
SUBSCRIPTION = {"type": "integer", "description": "Id from search_subscriptions"}
MONEYBIRD_ID = {"type": "string", "pattern": "^[0-9]+$"}
CONTACT_DETAILS = {name: {"type": "string"} for name in MONEYBIRD_FIELDS} | {
    "country": {"type": "string", "description": "Two letters, such as NL"}
}
NEW_LINE = {
    "description": {"type": "string"},
    "price": {
        "type": "number",
        "description": "Of one, including VAT if prices_are_incl_tax",
    },
    "amount": {"type": "string", "description": "Such as 1 or 2.5"},
    "ledger_account": {"type": "string", "description": "The name of the category"},
    "tax_rate": {
        "type": "string",
        "description": "The name, such as 21% btw, Geen btw or Marge",
    },
}
NEW_LINES = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": NEW_LINE,
        "required": ["description", "price", "ledger_account", "tax_rate"],
        "additionalProperties": False,
    },
}
LINES = {
    "type": "array",
    "description": "Only the lines to change, add or delete. A line with an id changes "
    "what is given of an existing line. A new line has no id, and needs a description, "
    "price, ledger_account and tax_rate",
    "items": {
        "type": "object",
        "properties": {
            "id": MONEYBIRD_ID,
            **NEW_LINE,
            "delete": {"type": "boolean"},
        },
        "required": [],
        "additionalProperties": False,
    },
}

UNPAID_STATES = ("open", "pending_payment", "late", "reminded")
PRODUCT = {
    "title": {"type": "string"},
    "description": {"type": "string", "description": "The text on the invoice"},
    "price": {"type": "number"},
    "frequency": {"type": "integer", "description": "Such as 3 for every 3 months"},
    "frequency_type": {
        "type": "string",
        "enum": ["day", "week", "month", "quarter", "year"],
    },
    "ledger_account": NEW_LINE["ledger_account"],
    "tax_rate": NEW_LINE["tax_rate"],
}
COPIED = (
    "description",
    "currency",
    "frequency",
    "frequency_type",
    "ledger_account_id",
    "tax_rate_id",
    "workflow_id",
    "document_style_id",
    "product_type",
    "vat_rate_type",
)


def change_moneybird(method, path, data=None):
    """Do a change, which may not be repeated when it is not clear what happened."""
    try:
        administration = get_moneybird_administration()
        if method == "download":
            return administration.download(path)
        if method == "upload":
            return administration.upload(path, data)
        return getattr(administration, method)(path, data=data or {})
    except MoneybirdNotConfiguredError as e:
        raise ToolError("Moneybird is not configured here.") from e
    except Administration.Unauthorized as e:
        raise ToolError("Landolfio may not change this on Moneybird.") from e
    except (Administration.InvalidData, Administration.NotFound) as e:
        raise ToolError(f"Moneybird refused this: {e}") from e
    except Administration.Error as e:
        raise ToolError(
            f"Moneybird gave an error: {e}. Check there whether it was processed "
            "before you try again."
        ) from e


def check_id(value):
    if not value.isdecimal():
        raise ToolError("Use an id of Moneybird, not a number or a reference.")
    return value


def check_contact_details(details):
    for name, value in details.items():
        if len(value) > 255:
            raise ToolError(f"{name} is too long.")
    try:
        if details.get("email"):
            validate_email(details["email"])
    except ValidationError as e:
        raise ToolError("This is not a valid email address.") from e
    if details.get("country") and details["country"] not in countries:
        raise ToolError("Give the country as two letters, such as NL.")


def get_country(contact):
    return contact.country and str(contact.country)


def describe_contact(contact):
    details = {name: getattr(contact, name) for name in MONEYBIRD_FIELDS}
    return details | {
        "id": contact.pk,
        "country": get_country(contact),
        "has_mandate": contact.has_mandate,
        "url": contact.moneybird_url,
    }


def push_contact(contact, *fields):
    try:
        contact.push_to_moneybird(*fields)
    except MoneybirdNotConfiguredError as e:
        raise ToolError("Moneybird is not configured here.") from e
    except (Administration.InvalidData, Administration.Unauthorized) as e:
        raise ToolError(f"Moneybird refused this: {e}") from e
    except Administration.Error as e:
        raise ToolError(
            f"Moneybird gave an error: {e}. Check there whether it was processed "
            "before you try again."
        ) from e
    return describe_contact(contact)


@tool(
    "View contact",
    {"contact": CONTACT},
    ["contact"],
    permission=USE_PERMISSION,
    readOnlyHint=True,
)
def get_contact(contact):
    """The address, phone, email and whether there is a mandate to collect invoices."""
    return describe_contact(get_contact_or_error(contact))


def prepare_new_contact(**details):
    check_contact_details(details)
    if not any(
        details.get(name, "").strip()
        for name in ("company_name", "first_name", "last_name")
    ):
        raise ToolError("Give a name or a company.")
    email = details.get("email")
    existing = email and Contact.objects.filter(email__iexact=email).first()
    if existing:
        raise ToolError(f"{existing} (id {existing.pk}) already has this email.")
    return details


@tool("Create contact", CONTACT_DETAILS, **CHANGE)
def create_contact(**details):
    """
    Create a customer or supplier on Moneybird and in Landolfio. Search first whether
    the contact already exists.
    """
    return push_contact(Contact(**prepare_new_contact(**details)))


def prepare_contact_changes(contact, **details):
    contact = get_contact_or_error(contact)
    check_contact_details(details)
    if not details:
        raise ToolError("Give what has to change.")
    return contact


@tool(
    "Change contact",
    {"contact": CONTACT, **CONTACT_DETAILS},
    ["contact"],
    destructiveHint=True,
    **CHANGE,
)
def update_contact(contact, **details):
    """Change only the given details of a contact, on Moneybird and in Landolfio."""
    contact = prepare_contact_changes(contact, **details)
    for name, value in details.items():
        setattr(contact, name, value)
    return push_contact(contact, tuple(details))


def prepare_mandate(contact, message=""):
    contact = get_contact_or_error(contact)
    if contact.has_mandate:
        raise ToolError("This contact already has a mandate.")
    if message and not contact.email:
        raise ToolError("This contact has no email address.")
    return contact


@tool("Make mandate link", {"contact": CONTACT}, ["contact"], **CHANGE)
def make_mandate_link(contact):
    """
    Make a new link with which a customer can give a mandate, to send yourself. It is
    valid for 14 days. Use this when the old link has expired.
    """
    contact = prepare_mandate(contact)
    path = f"contacts/{contact.moneybird_id}/moneybird_payments_mandate/url"
    return {"url": change_moneybird("post", path).get("url")}


@tool(
    "Email mandate request",
    {
        "contact": CONTACT,
        "message": {"type": "string", "description": "The text of the email"},
    },
    ["contact", "message"],
    **CHANGE,
)
def email_mandate_request(contact, message):
    """
    Let Moneybird email the customer a link to give a mandate. Explain in the message
    that it is done with a payment of 0.15 euros, once.
    """
    if not message.strip():
        raise ToolError("Give the text of the email.")
    contact = prepare_mandate(contact, message)
    change_moneybird(
        "post",
        f"contacts/{contact.moneybird_id}/moneybird_payments_mandate",
        {"mandate_request": {"email_message": message}},
    )
    return {"is_sent": True, "email": contact.email}


@tool("Make customer portal link", {"contact": CONTACT}, ["contact"], **CHANGE)
def make_portal_link(contact):
    """
    Make a link with which a customer sees the own invoices and subscriptions, to send
    yourself. It is valid for 1 hour, and everybody who has it can use it.
    """
    contact = get_contact_or_error(contact)
    return {"url": read_moneybird(f"customer_contact_portal/{contact.moneybird_id}")}


def describe_product(data, accounts, rates):
    return {
        "id": data["id"],
        "title": data.get("title"),
        "description": data.get("description"),
        "price": data.get("price"),
        "frequency": data.get("frequency"),
        "frequency_type": data.get("frequency_type"),
        "ledger_account": accounts.get(data.get("ledger_account_id")),
        "tax_rate": rates.get(data.get("tax_rate_id")),
    }


@tool(
    "Search products",
    {"query": {"type": "string"}, "page": {"type": "integer"}},
    permission=USE_PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def search_products(query="", page=1):
    """
    Find products on Moneybird, such as the rates for renting. One with a frequency can
    be used for a subscription, and decides its price.
    """
    params = {"per_page": 50, "page": max(page, 1)}
    if query:
        params["query"] = query
    products = read_moneybird("products", params)
    if not products:
        return []
    accounts, rates = get_ledger_accounts(), get_tax_rates("sales_invoice")
    return [describe_product(product, accounts, rates) for product in products]


def check_title(title, product=None):
    if not title.strip():
        raise ToolError("A product needs a title.")
    for found in read_moneybird("products", {"per_page": 50, "query": title}):
        name = (found.get("title") or "").strip().lower()
        if found["id"] != product and name == title.strip().lower():
            raise ToolError(f"{title} already exists, with the id {found['id']}.")


def prepare_product(product=None, like=None, **values):
    """What to send to Moneybird, and how the product was and becomes."""
    if not values:
        raise ToolError("Give what has to change.")
    if "title" in values:
        check_title(values["title"], product)
    if values.get("frequency", 1) < 1:
        raise ToolError("The frequency is at least 1.")
    accounts, rates = get_ledger_accounts(), get_tax_rates("sales_invoice")
    source = product or like
    old = read_moneybird(f"products/{check_id(source)}") if source else {}
    data = {name: old[name] for name in COPIED if like and old.get(name) is not None}
    data |= {
        name: values[name]
        for name in ("title", "description", "frequency", "frequency_type")
        if name in values
    }
    if "price" in values:
        data["price"] = str(values["price"])
    if "ledger_account" in values:
        data["ledger_account_id"] = find_ledger_account(
            values["ledger_account"], accounts
        )
    if "tax_rate" in values:
        data["tax_rate_id"] = find_by_name(values["tax_rate"], rates, "tax rate")
    if data.get("frequency_type"):
        data.setdefault("frequency", old.get("frequency") or 1)
    if not product and not (data.get("ledger_account_id") and data.get("tax_rate_id")):
        raise ToolError("Give a product to copy, or a ledger account and a tax rate.")
    before = describe_product(old, accounts, rates) if product else None
    base = old if product else {"id": None}
    return data, before, describe_product(base | data, accounts, rates)


def save_product(method, path, data):
    product = change_moneybird(method, path, {"product": data})
    return describe_product(
        product, get_ledger_accounts(), get_tax_rates("sales_invoice")
    )


@tool(
    "Create product",
    {
        "like": MONEYBIRD_ID
        | {"description": "Id from search_products of a product to copy the rest from"},
        **PRODUCT,
    },
    ["title", "price"],
    **CHANGE,
)
def create_product(**values):
    """
    Create a product, such as a rate for renting. Give an existing one of the same kind
    with like, so that the ledger account, tax rate and frequency are the same. Without
    it, a ledger_account and tax_rate are needed. Follow how the others are named, and
    give the price in the same way: compare it with an invoice to see if VAT is included.
    """
    data, _old, _new = prepare_product(**values)
    return save_product("post", "products", data)


@tool(
    "Change product",
    {
        "product": MONEYBIRD_ID | {"description": "Id from search_products"},
        **PRODUCT,
    },
    ["product"],
    destructiveHint=True,
    **CHANGE,
)
def update_product(product, **values):
    """
    Change only the given details of a product. It is not known whether running
    subscriptions with this product change along, so say that when the price changes,
    and create a new product for a price that is only for new renters.
    """
    data, _old, _new = prepare_product(product, **values)
    return save_product("patch", f"products/{product}", data)


def describe_subscription(data):
    subscription = SubscriptionResourceType.save_from_moneybird(data)
    return {
        "id": subscription.pk,
        "contact": str(subscription.contact),
        "reference": subscription.reference,
        "start_date": subscription.start_date,
        "end_date": subscription.end_date,
        "cancelled_at": subscription.cancelled_at,
        "url": subscription.moneybird_url,
    }


def prepare_subscription(contact, product, start_date, reference):
    contact = get_contact_or_error(contact)
    parse_day(start_date)
    if not reference.strip():
        raise ToolError("The reference needs the numbers of the assets.")
    data = read_moneybird(f"products/{check_id(product)}")
    if not data.get("frequency_type"):
        raise ToolError("This product is not for a subscription.")
    return contact, data


@tool(
    "Start subscription",
    {
        "contact": CONTACT,
        "product": MONEYBIRD_ID | {"description": "Id from search_products"},
        "start_date": DATE
        | {"description": "YYYY-MM-DD, the day of the first invoice, after today"},
        "reference": {
            "type": "string",
            "description": "The numbers of the assets, such as V12, B30",
        },
    },
    ["contact", "product", "start_date", "reference"],
    **CHANGE,
)
def start_subscription(contact, product, start_date, reference):
    """
    Start a subscription for a renter. Moneybird then sends the invoices by itself, from
    the start date. Check first that there is no running one for the same assets.
    """
    contact, _product = prepare_subscription(contact, product, start_date, reference)
    data = change_moneybird(
        "post",
        "subscriptions",
        {
            "subscription": {
                "contact_id": str(contact.moneybird_id),
                "product_id": product,
                "start_date": start_date,
                "reference": reference,
            }
        },
    )
    return describe_subscription(data)


def get_subscription_or_error(pk):
    subscription = Subscription.objects.filter(pk=pk).first()
    if subscription is None:
        raise ToolError("There is no subscription with this id.")
    return subscription


def read_running_products(subscription):
    """The products that a subscription has now or is going to have."""
    data = read_moneybird(f"subscriptions/{subscription.moneybird_id}")
    today = timezone.localdate().isoformat()
    if data.get("end_date") and data["end_date"] < today:
        raise ToolError(f"This subscription ended on {data['end_date']}.")
    return [
        item
        for item in data.get("subscription_products") or []
        if not item.get("end_date") or item["end_date"] >= today
    ]


@tool(
    "View subscription",
    {"subscription": SUBSCRIPTION},
    ["subscription"],
    permission=USE_PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def get_subscription(subscription):
    """
    The products and prices of a subscription, and the extra charges that are not on an
    invoice yet.
    """
    subscription = get_subscription_or_error(subscription)
    path = f"subscriptions/{subscription.moneybird_id}"
    data = read_moneybird(path)
    return describe_subscription(data) | {
        "products": [
            {
                "id": item.get("product_id"),
                "title": item["product"].get("title"),
                "price": item["product"].get("price"),
                "amount": item.get("amount"),
                "discount": item.get("discount"),
                "start_date": item.get("start_date"),
                "end_date": item.get("end_date"),
            }
            for item in data.get("subscription_products") or []
        ],
        "extra_charges": [
            {name: charge.get(name) for name in ("description", "amount", "price")}
            for charge in read_moneybird(f"{path}/additional_charges")
        ],
    }


def prepare_rate(subscription, product):
    subscription = get_subscription_or_error(subscription)
    running = read_running_products(subscription)
    if len(running) != 1:
        raise ToolError(
            "This subscription does not have exactly one product. Change it on "
            "Moneybird."
        )
    new = read_moneybird(f"products/{check_id(product)}")
    if not new.get("frequency_type"):
        raise ToolError("This product is not for a subscription.")
    old = running[0]
    if old["product_id"] == new["id"]:
        raise ToolError("The subscription already has this product.")
    data = {"product_id": product}
    data |= {name: old[name] for name in ("amount", "discount") if old.get(name)}
    return subscription, old["product"], new, data


@tool(
    "Change rate of subscription",
    {
        "subscription": SUBSCRIPTION,
        "product": MONEYBIRD_ID | {"description": "Id from search_products"},
    },
    ["subscription", "product"],
    destructiveHint=True,
    **CHANGE,
)
def change_subscription_product(subscription, product):
    """
    Give a running subscription another product, from now on. Moneybird then makes a
    separate invoice for the difference in price until the next period; it is not known
    whether that one is sent right away, so say so. The reference stays the same: when
    the renter gets another instrument, a colleague has to change it on Moneybird, or
    stop this subscription and start a new one.
    """
    subscription, _old, _new, data = prepare_rate(subscription, product)
    return describe_subscription(
        change_moneybird(
            "patch",
            f"subscriptions/{subscription.moneybird_id}",
            {"subscription": data},
        )
    )


def prepare_charge(subscription, product, description, price=None):
    subscription = get_subscription_or_error(subscription)
    if not read_running_products(subscription):
        raise ToolError("This subscription is not running.")
    if not description.strip():
        raise ToolError("Give a description.")
    found = read_moneybird(f"products/{check_id(product)}")
    data = {
        "product_id": product,
        "amount": "1",
        "period": "this_month",
        "description": description,
        "price": str(found["price"] if price is None else price),
    }
    return (
        subscription,
        describe_product(found, get_ledger_accounts(), get_tax_rates("sales_invoice")),
        data,
    )


@tool(
    "Charge extra with subscription",
    {
        "subscription": SUBSCRIPTION,
        "product": MONEYBIRD_ID
        | {
            "description": "Id from search_products. It decides the ledger account and "
            "the tax rate"
        },
        "description": {"type": "string", "description": "The text on the invoice"},
        "price": {"type": "number", "description": "If not that of the product"},
    },
    ["subscription", "product", "description"],
    **CHANGE,
)
def add_subscription_charge(subscription, product, description, price=None):
    """
    Charge something once, such as strings or damage, together with the next invoice of
    a running subscription. Moneybird sends that invoice by itself, and this cannot be
    undone here. Check with get_subscription that it is not charged already.
    """
    subscription, _product, data = prepare_charge(
        subscription, product, description, price
    )
    path = f"subscriptions/{subscription.moneybird_id}/additional_charges"
    charge = change_moneybird("post", path, data)
    return {name: charge.get(name) for name in ("id", "description", "price", "period")}


def prepare_end(subscription, end_date):
    subscription = get_subscription_or_error(subscription)
    day = parse_day(end_date)
    if subscription.end_date and subscription.end_date <= day:
        raise ToolError(f"It already ends on {subscription.end_date}.")
    return subscription


@tool(
    "Stop subscription",
    {
        "subscription": SUBSCRIPTION,
        "end_date": DATE | {"description": "YYYY-MM-DD, the last day"},
    },
    ["subscription", "end_date"],
    destructiveHint=True,
    **CHANGE,
)
def stop_subscription(subscription, end_date):
    """
    Stop a subscription on a day. Until then Moneybird still sends invoices. This cannot
    be undone here, and returns no deposit.
    """
    subscription = prepare_end(subscription, end_date)
    data = change_moneybird(
        "delete",
        f"subscriptions/{subscription.moneybird_id}",
        {"subscription": {"end_date": end_date}},
    )
    result = describe_subscription(data)
    if str(result["end_date"]) != end_date:
        result["warning"] = "The end date is different from what was asked. Check it."
    return result


def get_tax_rates(kind):
    rates = read_moneybird(
        "tax_rates", {"filter": f"active:true,tax_rate_type:{kind}", "per_page": 100}
    )
    return {rate["id"]: rate["name"] for rate in rates}


def convert_lines(lines, current, tax_kind):
    """
    The lines as Moneybird wants to have them, and for each of them what it was and
    what it becomes.
    """
    if not lines:
        return [], []
    accounts = get_ledger_accounts()
    rates = get_tax_rates(tax_kind)
    current = {line["id"]: line for line in current}
    details, changes = [], []
    for line in lines:
        old = None
        detail = {
            name: str(line[name])
            for name in ("id", "description", "price", "amount")
            if name in line
        }
        if "id" in line:
            if line["id"] not in current:
                raise ToolError(f"There is no line with the id {line['id']}.")
            old = current[line["id"]]
        elif line.get("delete"):
            raise ToolError("Give the id of the line to delete.")
        elif missing := [
            name
            for name in ("description", "price", "ledger_account", "tax_rate")
            if name not in line
        ]:
            raise ToolError(f"A new line needs: {', '.join(missing)}.")
        if line.get("ledger_account"):
            account = find_ledger_account(line["ledger_account"], accounts)
            detail["ledger_account_id"] = account
        if line.get("tax_rate"):
            detail["tax_rate_id"] = find_by_name(line["tax_rate"], rates, "tax rate")
        if line.get("delete"):
            detail = {"id": line["id"], "_destroy": True}
        details.append(detail)
        new = None if line.get("delete") else (old or {"amount": "1"}) | detail
        changes.append(
            [
                data
                and describe_line(data, accounts)
                | {"tax_rate": rates.get(data.get("tax_rate_id"))}
                for data in (old, new)
            ]
        )
    return details, changes


def describe_draft(data):
    accounts = get_ledger_accounts()
    return summarize_invoice(data) | {
        "lines": [describe_line(line, accounts) for line in data.get("details") or []]
    }


def prepare_new_invoice(contact, lines, reference=""):
    contact = get_contact_or_error(contact)
    if not lines:
        raise ToolError("An invoice needs lines.")
    details, changes = convert_lines(lines, [], "sales_invoice")
    data = {
        "contact_id": str(contact.moneybird_id),
        "reference": reference,
        "prices_are_incl_tax": True,
        "details_attributes": details,
    }
    return contact, data, changes


@tool(
    "Create draft invoice",
    {"contact": CONTACT, "reference": {"type": "string"}, "lines": NEW_LINES},
    ["contact", "lines"],
    **CHANGE,
)
def create_draft_invoice(contact, lines, reference=""):
    """
    Create a draft of a sales invoice, with prices including VAT. Nothing is sent: that
    is a separate step with send_invoice. Look at an earlier invoice of the same
    kind for the ledger accounts and tax rates.
    """
    _contact, data, _changes = prepare_new_invoice(contact, lines, reference)
    return describe_draft(
        change_moneybird("post", "sales_invoices", {"sales_invoice": data})
    )


def prepare_draft_changes(invoice, reference=None, lines=()):
    data = read_moneybird(f"sales_invoices/{check_id(invoice)}")
    if data.get("state") != "draft":
        raise ToolError("Only a draft can be changed. Use a credit invoice instead.")
    if reference is None and not lines:
        raise ToolError("Give what has to change.")
    details, changes = convert_lines(lines, data.get("details") or [], "sales_invoice")
    changed = {} if reference is None else {"reference": reference}
    if details:
        changed["details_attributes"] = details
    return data, changed, changes


@tool(
    "Change draft invoice",
    {
        "invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"},
        "reference": {"type": "string"},
        "lines": LINES,
    },
    ["invoice"],
    destructiveHint=True,
    **CHANGE,
)
def update_draft_invoice(invoice, reference=None, lines=()):
    """Change a sales invoice that is still a draft. Nothing is sent."""
    _data, changed, _changes = prepare_draft_changes(invoice, reference, lines)
    path = f"sales_invoices/{invoice}"
    return describe_draft(change_moneybird("patch", path, {"sales_invoice": changed}))


def prepare_credit(invoice, credited_lines, lines=()):
    data = read_moneybird(f"sales_invoices/{check_id(invoice)}")
    if data.get("state") in ("draft", "scheduled"):
        raise ToolError("This invoice is not sent yet, so it needs no credit invoice.")
    current = {line["id"]: line for line in data.get("details") or []}
    if not credited_lines or not set(credited_lines) <= current.keys():
        raise ToolError("Give the ids of the lines to credit, from get_invoice.")
    details, changes = convert_lines(lines, [], "sales_invoice")
    return data, [current[pk] for pk in credited_lines], details, changes


@tool(
    "Create draft credit invoice",
    {
        "invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"},
        "credited_lines": {
            "type": "array",
            "items": MONEYBIRD_ID,
            "description": "The ids of the lines to credit, from get_invoice",
        },
        "lines": NEW_LINES
        | {"description": "What is charged on it, such as damage or a last month"},
    },
    ["invoice", "credited_lines"],
    **CHANGE,
)
def create_draft_credit_invoice(invoice, credited_lines, lines=()):
    """
    Create a draft of a credit invoice for lines of a sent invoice, for example for only
    the deposit. Check first that there is no credit invoice for it yet, also not a
    draft. Nothing is sent, which is a separate step with send_invoice. Nothing is paid
    back: a colleague does that.
    """
    _data, _credited, details, _changes = prepare_credit(invoice, credited_lines, lines)
    draft = change_moneybird(
        "patch",
        f"sales_invoices/{invoice}/duplicate_creditinvoice",
        {"detail_ids": list(credited_lines)},
    )
    if not details:
        return describe_draft(draft)
    try:
        draft = change_moneybird(
            "patch",
            f"sales_invoices/{draft['id']}",
            {"sales_invoice": {"details_attributes": details}},
        )
    except ToolError as e:
        return describe_draft(draft) | {
            "warning": f"The draft exists, but without the extra lines: {e}"
        }
    return describe_draft(draft)


def prepare_deletion(invoice):
    data = read_moneybird(f"sales_invoices/{check_id(invoice)}")
    if data.get("state") != "draft":
        raise ToolError("Only a draft can be deleted. Use a credit invoice instead.")
    return data


@tool(
    "Delete draft invoice",
    {"invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"}},
    ["invoice"],
    destructiveHint=True,
    **CHANGE,
)
def delete_draft_invoice(invoice):
    """
    Delete a sales invoice or credit invoice that is still a draft. This cannot be
    undone. A draft credit invoice for a deposit can mean that the customer still has to
    get it back, so check that first.
    """
    prepare_deletion(invoice)
    change_moneybird("delete", f"sales_invoices/{invoice}")
    return {"id": invoice, "is_deleted": True}


def prepare_sending(invoice, method, total):
    """The draft, and the address if Moneybird emails it."""
    data = read_moneybird(f"sales_invoices/{check_id(invoice)}")
    if data.get("state") != "draft":
        raise ToolError("Only a draft can be sent.")
    if Decimal(data["total_price_incl_tax"]) != Decimal(str(total)):
        raise ToolError("The total is different. Look at the draft again.")
    if method == "manual":
        return data, None
    contact = data.get("contact") or {}
    email = contact.get("send_invoices_to_email") or contact.get("email")
    if not email:
        raise ToolError("This contact has no email address.")
    return data, email


@tool(
    "Send invoice",
    {
        "invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"},
        "method": {
            "type": "string",
            "enum": ["manual", "email"],
            "description": "manual sends no email: Moneybird only makes the invoice "
            "final, and the user gives it to the customer. With email, Moneybird emails "
            "it to the customer right away",
        },
        "total": {
            "type": "number",
            "description": "The total_incl_tax of the draft that you looked at",
        },
        "message": {
            "type": "string",
            "description": "The text of the email, only if it is not the usual text",
        },
    },
    ["invoice", "method", "total"],
    destructiveHint=True,
    **CHANGE,
)
def send_invoice(invoice, method, total, message=""):
    """
    Make a draft invoice or credit invoice final, so that it gets its number and date.
    This cannot be undone. Use manual unless the user asks for an email, and say clearly
    whether an email goes out. Look at the contact, lines and total of the draft first.
    """
    _data, email = prepare_sending(invoice, method, total)
    sending = {"delivery_method": "Manual"}
    if email:
        sending = {"delivery_method": "Email", "email_address": email}
        if message.strip():
            sending["email_message"] = message
    path = f"sales_invoices/{invoice}"
    change_moneybird(
        "patch", f"{path}/send_invoice", {"sales_invoice_sending": sending}
    )
    data = read_moneybird(path)
    return summarize_invoice(data) | {
        "is_emailed_to": email,
        "customer_url": data.get("url"),
    }


def read_unpaid_invoice(invoice):
    data = read_moneybird(f"sales_invoices/{check_id(invoice)}")
    if data.get("state") not in UNPAID_STATES:
        raise ToolError("This is not a sent invoice that still has to be paid.")
    return data


def prepare_pause(invoice, is_paused):
    data = read_unpaid_invoice(invoice)
    if bool(data.get("paused")) == is_paused:
        raise ToolError("It is already paused." if is_paused else "It is not paused.")
    return data


@tool(
    "Pause reminders",
    {
        "invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"},
        "is_paused": {"type": "boolean", "description": "False to continue again"},
    },
    ["invoice", "is_paused"],
    **CHANGE,
)
def pause_reminders(invoice, is_paused):
    """
    Stop the automatic steps for an unpaid invoice, such as reminders, for example when
    the customer has arranged to pay later. Or let them continue: then Moneybird can
    send a reminder to the customer again.
    """
    prepare_pause(invoice, is_paused)
    action = "pause" if is_paused else "resume"
    change_moneybird("post", f"sales_invoices/{invoice}/{action}")
    return summarize_invoice(read_moneybird(f"sales_invoices/{invoice}"))


@tool(
    "Mark invoice as uncollectible",
    {
        "invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"},
        "date": DATE,
    },
    ["invoice", "date"],
    destructiveHint=True,
    **CHANGE,
)
def mark_as_uncollectible(invoice, date):
    """
    Mark an unpaid invoice as one that will never be paid, from a date. This changes the
    revenue and maybe the VAT. Only propose it when the user says that it will not be
    paid anymore, not when it is only late.
    """
    read_unpaid_invoice(invoice)
    change_moneybird(
        "patch",
        f"sales_invoices/{invoice}/mark_as_uncollectible",
        {"uncollectible_date": parse_day(date).isoformat()},
    )
    return summarize_invoice(read_moneybird(f"sales_invoices/{invoice}"))


def prepare_settlement(invoice):
    data = read_moneybird(f"sales_invoices/{check_id(invoice)}")
    original = data.get("original_sales_invoice_id")
    if not original:
        raise ToolError("This is not a credit invoice for another invoice.")
    original = read_moneybird(f"sales_invoices/{original}")
    if {"draft", "scheduled"} & {data.get("state"), original.get("state")}:
        raise ToolError("Both invoices have to be sent first.")
    total = Decimal(data["total_price_incl_tax"])
    if total >= 0 or Decimal(data.get("total_unpaid") or 0) != total:
        raise ToolError("A part of this credit invoice is already paid or settled.")
    if Decimal(original.get("total_unpaid") or 0) < -total:
        raise ToolError(
            "Less than this is unpaid on the original invoice, so the customer has to "
            "get money back instead."
        )
    return data, original, -total


@tool(
    "Settle credit invoice",
    {"invoice": MONEYBIRD_ID | {"description": "Id of the credit invoice"}},
    ["invoice"],
    destructiveHint=True,
    **CHANGE,
)
def settle_credit_invoice(invoice):
    """
    Settle a sent credit invoice with the unpaid invoice that it is for, so that neither
    stays open. Not for an invoice that was paid, such as most deposits: then the
    customer has to get the money back.
    """
    _credit, original, _amount = prepare_settlement(invoice)
    change_moneybird(
        "patch", f"sales_invoices/{invoice}/register_payment_creditinvoice"
    )
    return [
        summarize_invoice(read_moneybird(f"sales_invoices/{pk}"))
        for pk in (invoice, original["id"])
    ]


def prepare_booking(invoice, ledger_account, date):
    data = read_unpaid_invoice(invoice)
    if Decimal(data.get("total_unpaid") or 0) <= 0:
        raise ToolError("The customer does not have to pay this invoice.")
    accounts = get_ledger_accounts()
    account = find_ledger_account(ledger_account, accounts)
    return data, account, accounts[account], parse_day(date)


@tool(
    "Book invoice as paid without the bank",
    {
        "invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"},
        "ledger_account": {
            "type": "string",
            "description": "The name of the ledger account where the amount goes, such "
            "as the one for private withdrawals",
        },
        "date": DATE,
    },
    ["invoice", "ledger_account", "date"],
    destructiveHint=True,
    **CHANGE,
)
def book_invoice_payment(invoice, ledger_account, date):
    """
    Mark a sent invoice as paid by booking what is unpaid on a ledger account, when no
    money comes in on the bank. For example when the owner got something private for it.
    Use link_transaction when there is a bank transaction, and mark_as_uncollectible when
    it will not be paid.
    """
    data, account, _name, day = prepare_booking(invoice, ledger_account, date)
    change_moneybird(
        "post",
        f"sales_invoices/{invoice}/payments",
        {
            "payment": {
                "payment_date": day.isoformat(),
                "price": data["total_unpaid"],
                "manual_payment_action": "balance_settlement",
                "ledger_account_id": account,
            }
        },
    )
    return summarize_invoice(read_moneybird(f"sales_invoices/{invoice}"))


def prepare_document_changes(
    kind, document, contact=None, reference=None, date=None, due_date=None, lines=()
):
    path = f"documents/{DOCUMENTS[kind]}/{check_id(document)}"
    data = read_moneybird(path)
    changed = {}
    if contact is not None:
        changed["contact_id"] = str(get_contact_or_error(contact).moneybird_id)
    if reference is not None:
        changed["reference"] = reference
    for name, value in (("date", date), ("due_date", due_date)):
        if value is not None:
            changed[name] = parse_day(value).isoformat()
    details, changes = convert_lines(
        lines, data.get("details") or [], "purchase_invoice"
    )
    if details:
        changed["details_attributes"] = details
    if not changed:
        raise ToolError("Give what has to change.")
    return path, data, changed, changes


@tool(
    "Change purchase invoice",
    {
        "kind": DOCUMENT_KIND,
        "document": MONEYBIRD_ID | {"description": "Id from search_documents"},
        "contact": CONTACT | {"description": "The supplier, from search_contacts"},
        "reference": {"type": "string"},
        "date": DATE,
        "due_date": DATE,
        "lines": LINES,
    },
    ["kind", "document"],
    destructiveHint=True,
    **CHANGE,
)
def update_document(kind, document, **changes):
    """
    Change a purchase invoice or receipt, for example the ledger account of a line or
    the supplier. Be careful with a date, price or tax rate in a quarter of which the
    VAT return is done: tell that the return may have to be corrected.
    """
    path, _data, changed, _lines = prepare_document_changes(kind, document, **changes)
    data = change_moneybird("patch", path, {kind: changed})
    accounts = get_ledger_accounts()
    return summarize_document(kind, data) | {
        "lines": [describe_line(line, accounts) for line in data.get("details") or []]
    }


def limit_amount(amount, unpaid):
    if not unpaid:
        raise ToolError("This is already paid.")
    return min(amount, unpaid)


def describe_transaction(pk):
    data = read_moneybird(f"financial_mutations/{pk}")
    return {
        "id": data["id"],
        "state": data.get("state"),
        "not_processed_amount": data.get("amount_open"),
    }


def find_document(document):
    for kind, path in DOCUMENTS.items():
        try:
            return kind, read_moneybird(f"documents/{path}/{check_id(document)}")
        except ToolError as e:
            if not isinstance(e.__cause__, Administration.NotFound):
                raise
    raise ToolError("This purchase invoice or receipt does not exist.")


def get_document_name(kind, data):
    document = summarize_document(kind, data)
    return f"{document['reference']} · {document['supplier']}"


def get_invoice_name(data):
    invoice = summarize_invoice(data)
    return f"{invoice['number']} · {invoice['contact']}"


def prepare_link(transaction, ledger_account=None, invoice=None, document=None):
    """The transaction, and the type, id, name and amount of what to link to it."""
    if [ledger_account, invoice, document].count(None) != 2:
        raise ToolError("Give an invoice, a document or a ledger account.")
    data = read_moneybird(f"financial_mutations/{check_id(transaction)}")
    if data.get("state") == "processed":
        raise ToolError("This transaction is already processed.")
    amount = abs(Decimal(data.get("amount_open") or data["amount"]))
    if ledger_account is not None:
        accounts = get_ledger_accounts()
        pk = find_ledger_account(ledger_account, accounts)
        return data, "LedgerAccount", pk, accounts[pk], amount
    if invoice is not None:
        found = read_moneybird(f"sales_invoices/{check_id(invoice)}")
        if found.get("state") == "draft":
            raise ToolError("This invoice is still a draft.")
        unpaid = abs(Decimal(found.get("total_unpaid") or 0))
        name = get_invoice_name(found)
        return data, "SalesInvoice", invoice, name, limit_amount(amount, unpaid)
    kind, found = find_document(document)
    paid = sum(Decimal(p["price"]) for p in found.get("payments") or [])
    unpaid = abs(Decimal(found["total_price_incl_tax"]) - paid)
    name = get_document_name(kind, found)
    return data, "Document", document, name, limit_amount(amount, unpaid)


@tool(
    "Process bank transaction",
    {
        "transaction": MONEYBIRD_ID | {"description": "Id from search_transactions"},
        "invoice": MONEYBIRD_ID | {"description": "Id from search_invoices"},
        "document": MONEYBIRD_ID | {"description": "Id from search_documents"},
        "ledger_account": {"type": "string", "description": "Name of the category"},
    },
    ["transaction"],
    **CHANGE,
)
def link_transaction(transaction, **target):
    """
    Link a bank transaction to the sales invoice, purchase invoice or ledger account
    that it is for, for at most what is not paid yet. Only propose it when the name,
    amount or invoice number shows that they belong together.
    """
    _data, kind, pk, _name, amount = prepare_link(transaction, **target)
    change_moneybird(
        "patch",
        f"financial_mutations/{transaction}/link_booking",
        {
            "booking_type": kind,
            "booking_id": pk,
            "price_base": str(amount),
        },
    )
    return describe_transaction(transaction)


def prepare_unlink(transaction, booking):
    """The transaction, and the type, name and amount of what to unlink from it."""
    data = read_moneybird(f"financial_mutations/{check_id(transaction)}")
    for found in data.get("ledger_account_bookings") or []:
        if found["id"] == booking:
            name = get_ledger_accounts().get(found.get("ledger_account_id"))
            return data, "LedgerAccountBooking", name, found["price"]
    for found in data.get("payments") or []:
        if found["id"] == booking:
            kind, pk = found.get("invoice_type"), found.get("invoice_id")
            name = f"{kind} {pk}"
            if kind == "SalesInvoice":
                name = get_invoice_name(read_moneybird(f"sales_invoices/{pk}"))
            elif kind == "Document":
                name = get_document_name(*find_document(pk))
            return data, "Payment", name, found["price"]
    raise ToolError("This is not linked to the transaction.")


@tool(
    "Undo link of bank transaction",
    {
        "transaction": MONEYBIRD_ID | {"description": "Id from search_transactions"},
        "booking": MONEYBIRD_ID
        | {"description": "The booking in linked_to of the transaction"},
    },
    ["transaction", "booking"],
    destructiveHint=True,
    **CHANGE,
)
def unlink_transaction(transaction, booking):
    """
    Undo that a bank transaction is linked to an invoice, document or ledger account.
    An invoice is then unpaid again. Link the transaction to the right one afterwards,
    and be careful when it is from a quarter or year that is finished.
    """
    _data, kind, _name, _amount = prepare_unlink(transaction, booking)
    change_moneybird(
        "delete",
        f"financial_mutations/{transaction}/unlink_booking",
        {"booking_type": kind, "booking_id": booking},
    )
    return describe_transaction(transaction)
