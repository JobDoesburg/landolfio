"""What a change on Moneybird is going to do, for the person who has to approve it."""

from decimal import Decimal, InvalidOperation

from django.utils.dateparse import parse_date
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounting.models import Contact
from mcp_server.tools import moneybird_changes as changes
from mcp_server.tools import customers, moneybird_contacts, moneybird_documents
from mcp_server.tools.bookkeeping import summarize_document
from mcp_server.tools.invoices import summarize_invoice

LABELS = {
    "company_name": gettext_lazy("Company"),
    "first_name": gettext_lazy("First name"),
    "last_name": gettext_lazy("Last name"),
    "address_1": gettext_lazy("Address"),
    "address_2": gettext_lazy("Address (continued)"),
    "zip_code": gettext_lazy("Postal code"),
    "city": gettext_lazy("City"),
    "country": gettext_lazy("Country"),
    "phone": gettext_lazy("Phone"),
    "email": gettext_lazy("Email"),
}

FREQUENCIES = {
    "day": gettext_lazy("day"),
    "week": gettext_lazy("week"),
    "month": gettext_lazy("month"),
    "quarter": gettext_lazy("quarter"),
    "year": gettext_lazy("year"),
}


def show_date(value):
    day = parse_date(str(value)) if value else None
    return date_format(day, "j F Y") if day else "–"


def show_price(value):
    try:
        return f"€ {Decimal(str(value)):.2f}"
    except InvalidOperation:
        return str(value)


def show_line(line):
    if line is None:
        return "–"
    amount = line["amount"] or "1"
    parts = (
        f"{amount} × {show_price(line['price'])}",
        line["description"],
        line["ledger_account"],
        line.get("tax_rate"),
    )
    return " · ".join(filter(None, parts))


def make_row(label, new, old=None):
    row = {"label": str(label), "new": str(new)}
    return row if old is None else row | {"old": str(old)}


def get_line_rows(lines):
    for old, new in lines:
        if old is None:
            yield make_row(_("New line"), show_line(new))
        elif new is None:
            yield make_row(_("Delete line"), show_line(old))
        else:
            yield make_row(_("Line"), show_line(new), show_line(old))


def show_contact(contact):
    return " · ".join(filter(None, [str(contact), contact.city, contact.email]))


def preview_new_contact(**details):
    details = changes.prepare_new_contact(**details)
    return {"rows": [make_row(LABELS[name], new) for name, new in details.items()]}


def preview_contact(contact, **details):
    contact = changes.prepare_contact_changes(contact, **details)
    return {
        "subject": show_contact(contact),
        "url": contact.moneybird_url,
        "rows": [
            make_row(LABELS[name], new or "–", getattr(contact, name) or "–")
            for name, new in details.items()
        ],
    }


def preview_mandate(contact, message=""):
    contact = changes.prepare_mandate(contact, message)
    rows = []
    if message:
        rows = [make_row(_("Email to"), contact.email), make_row(_("Text"), message)]
    return {
        "subject": show_contact(contact),
        "url": contact.moneybird_url,
        "rows": rows,
        "is_email": bool(message),
    }


def show_product(product):
    frequency = "–"
    if product["frequency_type"]:
        unit = FREQUENCIES[product["frequency_type"]]
        frequency = f"{product['frequency'] or 1} × {unit}"
    return {
        _("Name"): product["title"] or "–",
        _("Description"): product["description"] or "–",
        _("Price"): show_price(product["price"]),
        _("Frequency"): frequency,
        _("Category"): product["ledger_account"] or "–",
        _("VAT"): product["tax_rate"] or "–",
    }


def preview_new_product(**values):
    _data, _old, product = changes.prepare_product(**values)
    return {
        "rows": [make_row(label, new) for label, new in show_product(product).items()]
    }


def preview_product(product, **values):
    _data, old, new = changes.prepare_product(product, **values)
    before = show_product(old)
    return {
        "subject": old["title"] or old["description"],
        "rows": [
            make_row(label, value, before[label])
            for label, value in show_product(new).items()
            if value != before[label]
        ],
    }


def preview_new_subscription(contact, product, start_date, reference):
    contact, data = changes.prepare_subscription(
        contact, product, start_date, reference
    )
    name = data.get("title") or data.get("description")
    return {
        "subject": show_contact(contact),
        "url": contact.moneybird_url,
        "rows": [
            make_row(_("Product"), f"{name} · {show_price(data.get('price'))}"),
            make_row(_("Start date"), show_date(start_date)),
            make_row(_("Reference"), reference),
        ],
    }


def preview_portal(contact):
    contact = changes.get_contact_or_error(contact)
    return {"subject": show_contact(contact), "url": contact.moneybird_url, "rows": []}


def describe_subscription(subscription):
    return {
        "subject": f"{subscription.contact} · {subscription.reference}",
        "url": subscription.moneybird_url,
    }


def preview_rate(subscription, product):
    subscription, old, new, _data = changes.prepare_rate(subscription, product)
    names = [
        f"{data.get('title') or data.get('description')} · {show_price(data['price'])}"
        for data in (new, old)
    ]
    note = _("Moneybird makes one for the difference in price until the next period")
    return describe_subscription(subscription) | {
        "rows": [
            make_row(_("Product"), *names),
            make_row(_("Separate invoice"), note),
        ]
    }


def preview_charge(subscription, product, description, price=None):
    subscription, product, data = changes.prepare_charge(
        subscription, product, description, price
    )
    return describe_subscription(subscription) | {
        "rows": [
            make_row(_("Description"), description),
            make_row(_("Price"), show_price(data["price"])),
            make_row(_("Category"), product["ledger_account"] or "–"),
            make_row(_("VAT"), product["tax_rate"] or "–"),
        ]
    }


def preview_end(subscription, end_date):
    subscription = changes.prepare_end(subscription, end_date)
    return describe_subscription(subscription) | {
        "rows": [
            make_row(
                _("End date"), show_date(end_date), show_date(subscription.end_date)
            )
        ],
    }


def preview_new_invoice(contact, lines, reference=""):
    contact, _data, line_changes = changes.prepare_new_invoice(
        contact, lines, reference
    )
    rows = [make_row(_("Reference"), reference)] if reference else []
    return {
        "subject": show_contact(contact),
        "url": contact.moneybird_url,
        "rows": [*rows, *get_line_rows(line_changes)],
    }


def describe_invoice(data):
    invoice = summarize_invoice(data)
    name = invoice["number"] or _("Draft")
    return {
        "subject": f"{name} · {invoice['contact']}",
        "url": invoice["url"],
    }


def preview_draft(invoice, reference=None, lines=()):
    data, _changed, line_changes = changes.prepare_draft_changes(
        invoice, reference, lines
    )
    rows = []
    if reference is not None:
        old = data.get("reference") or "–"
        rows = [make_row(_("Reference"), reference or "–", old)]
    return describe_invoice(data) | {"rows": [*rows, *get_line_rows(line_changes)]}


def preview_credit(invoice, credited_lines, lines=()):
    data, credited, _details, line_changes = changes.prepare_credit(
        invoice, credited_lines, lines
    )
    rows = [
        make_row(
            _("Credit"),
            f"{line.get('amount') or 1} × {show_price(line.get('price'))} · "
            f"{line.get('description')}",
        )
        for line in credited
    ]
    return describe_invoice(data) | {"rows": [*rows, *get_line_rows(line_changes)]}


def preview_settlement(invoice):
    data, original, amount = changes.prepare_settlement(invoice)
    return describe_invoice(data) | {
        "rows": [
            make_row(_("Settle with"), changes.get_invoice_name(original)),
            make_row(_("Amount"), show_price(amount)),
        ]
    }


def preview_document(kind, document, **values):
    _path, data, changed, line_changes = changes.prepare_document_changes(
        kind, document, **values
    )
    old = summarize_document(kind, data)
    rows = []
    if "contact" in values:
        supplier = Contact.objects.get(pk=values["contact"])
        rows.append(make_row(_("Supplier"), supplier, old["supplier"] or "–"))
    if "reference" in changed:
        rows.append(
            make_row(
                _("Reference"), changed["reference"] or "–", old["reference"] or "–"
            )
        )
    for name, label in (("date", _("Date")), ("due_date", _("Due date"))):
        if name in changed:
            rows.append(make_row(label, show_date(changed[name]), show_date(old[name])))
    return {
        "subject": " · ".join(
            filter(None, [old["reference"], old["supplier"], show_date(old["date"])])
        ),
        "url": old["url"],
        "rows": [*rows, *get_line_rows(line_changes)],
    }


def describe_transaction(data):
    parts = [show_date(data.get("date")), show_price(data["amount"])]
    return {
        "subject": " · ".join(filter(None, [*parts, data.get("contra_account_name")]))
    }


def preview_link(transaction, **target):
    data, _kind, _pk, name, amount = changes.prepare_link(transaction, **target)
    return describe_transaction(data) | {
        "rows": [
            make_row(_("Description"), data.get("message") or "–"),
            make_row(_("Belongs to"), name),
            make_row(_("Amount"), show_price(amount)),
        ],
    }


def preview_unlink(transaction, booking):
    data, _kind, name, amount = changes.prepare_unlink(transaction, booking)
    return describe_transaction(data) | {
        "rows": [
            make_row(_("Description"), data.get("message") or "–"),
            make_row(_("Belongs to"), "–", name),
            make_row(_("Amount"), show_price(amount)),
        ],
    }


def preview_new_document(kind, contact, date, lines, reference="", due_date=None):
    contact, _data, line_changes = moneybird_documents.prepare_document(
        kind, contact, date, lines, reference, due_date
    )
    rows = [make_row(_("Date"), show_date(date))]
    if due_date:
        rows.append(make_row(_("Due date"), show_date(due_date)))
    if reference:
        rows.append(make_row(_("Reference"), reference))
    return {
        "subject": show_contact(contact),
        "url": contact.moneybird_url,
        "rows": [*rows, *get_line_rows(line_changes)],
    }


def preview_attachment(kind, document, asset, photo):
    data, _attachment = moneybird_documents.prepare_attachment(
        kind, document, asset, photo
    )
    subject, url = moneybird_documents.describe_target(kind, data)
    return {
        "subject": subject,
        "url": url,
        "rows": [make_row(_("Photo"), f"{asset} · {photo}")],
    }


def preview_deletion(invoice):
    data = changes.prepare_deletion(invoice)
    accounts = changes.get_ledger_accounts()
    lines = data.get("details") or []
    return describe_invoice(data) | {
        "rows": list(
            get_line_rows(
                (changes.describe_line(line, accounts), None) for line in lines
            )
        )
    }


def preview_sending(invoice, method, total, message=""):
    data, email = changes.prepare_sending(invoice, method, total)
    accounts = changes.get_ledger_accounts()
    rows = []
    if email:
        rows = [
            make_row(_("Email to"), email),
            make_row(_("Text"), message.strip() or _("The usual text of Moneybird")),
        ]
    rows += [
        make_row(_("Line"), show_line(changes.describe_line(line, accounts)))
        for line in data.get("details") or []
    ]
    rows.append(make_row(_("Total"), show_price(data["total_price_incl_tax"])))
    contact = Contact.objects.filter(moneybird_id=data.get("contact_id")).first()
    if contact and contact.has_mandate and Decimal(data["total_price_incl_tax"]) > 0:
        rows.append(
            make_row(
                _("Mandate"), _("Moneybird can collect this from the bank account")
            )
        )
    return describe_invoice(data) | {
        "rows": rows,
        "is_email": bool(email),
        "notice": (
            _("An email goes to the customer right away.")
            if email
            else _("No email goes out. You give the invoice to the customer yourself.")
        ),
        "button": _("Send the email") if email else _("Mark as sent manually"),
    }


def preview_note(text, **target):
    _path, data = customers.prepare_note(text, **target)
    if "contact" in target:
        contact = Contact.objects.get(pk=target["contact"])
        subject, url = show_contact(contact), contact.moneybird_url
    elif target["kind"] == "sales_invoice":
        subject, url = describe_invoice(data).values()
    elif target["kind"] == "contract":
        contract = customers.summarize_contract(data)
        name = contract["number"] or _("Draft")
        subject, url = f"{name} · {contract['contact']}", contract["url"]
    else:
        document = summarize_document(target["kind"], data)
        subject = f"{document['reference'] or '–'} · {document['supplier']}"
        url = document["url"]
    return {"subject": subject, "url": url, "rows": [make_row(_("Note"), text)]}


def preview_pause(invoice, is_paused):
    data = changes.prepare_pause(invoice, is_paused)
    states = [_("automatic"), _("paused")]
    return describe_invoice(data) | {
        "rows": [
            make_row(_("Unpaid"), show_price(data.get("total_unpaid"))),
            make_row(_("Reminders"), states[is_paused], states[not is_paused]),
        ]
    }


def preview_uncollectible(invoice, date):
    data = changes.read_unpaid_invoice(invoice)
    changes.parse_day(date)
    return describe_invoice(data) | {
        "rows": [
            make_row(_("Unpaid"), show_price(data.get("total_unpaid"))),
            make_row(_("Uncollectible from"), show_date(date)),
        ]
    }


def preview_booking(invoice, ledger_account, date):
    data, _account, name, day = changes.prepare_booking(invoice, ledger_account, date)
    return describe_invoice(data) | {
        "rows": [
            make_row(_("Amount"), show_price(data["total_unpaid"])),
            make_row(_("Ledger account"), name),
            make_row(_("Date"), show_date(day)),
        ]
    }


def preview_archive(contact):
    contact = moneybird_contacts.prepare_archive(contact)
    return {
        "subject": show_contact(contact),
        "url": contact.moneybird_url,
        "rows": [
            make_row(_("Used in Landolfio"), _("yes") if contact.is_used else _("no"))
        ],
    }


PREVIEWS = {
    "create_contact": preview_new_contact,
    "update_contact": preview_contact,
    "make_mandate_link": preview_mandate,
    "email_mandate_request": preview_mandate,
    "create_product": preview_new_product,
    "update_product": preview_product,
    "start_subscription": preview_new_subscription,
    "stop_subscription": preview_end,
    "change_subscription_product": preview_rate,
    "add_subscription_charge": preview_charge,
    "make_portal_link": preview_portal,
    "settle_credit_invoice": preview_settlement,
    "book_invoice_payment": preview_booking,
    "unlink_transaction": preview_unlink,
    "create_document": preview_new_document,
    "add_attachment": preview_attachment,
    "delete_draft_invoice": preview_deletion,
    "send_invoice": preview_sending,
    "add_moneybird_note": preview_note,
    "pause_reminders": preview_pause,
    "mark_as_uncollectible": preview_uncollectible,
    "archive_contact": preview_archive,
    "create_draft_invoice": preview_new_invoice,
    "update_draft_invoice": preview_draft,
    "create_draft_credit_invoice": preview_credit,
    "update_document": preview_document,
    "link_transaction": preview_link,
}
