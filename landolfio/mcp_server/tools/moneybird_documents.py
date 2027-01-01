"""Making purchase invoices and receipts on Moneybird, and the files with them."""

import os
from io import BytesIO
from threading import Lock

import pypdfium2
from PIL import Image

from inventory.thumbnails import render_thumbnail
from mcp_server.tools.assets import NUMBER, get_asset_or_error
from mcp_server.tools.base import DATE, ToolError, WithImages, tool
from mcp_server.tools.bookkeeping import (
    DOCUMENT_KIND,
    DOCUMENTS,
    parse_day,
    summarize_document,
)
from mcp_server.tools.bookkeeping import PERMISSION as VIEW_PERMISSION
from mcp_server.tools.invoices import (
    describe_line,
    get_contact_or_error,
    get_ledger_accounts,
    join_filters,
    read_moneybird,
    summarize_invoice,
)
from mcp_server.tools.moneybird_changes import (
    CHANGE,
    CONTACT,
    MONEYBIRD_ID,
    NEW_LINES,
    change_moneybird,
    check_id,
    convert_lines,
    get_document_name,
    get_invoice_name,
)
from mcp_server.tools.photos import LARGE_SIZE

PATHS = {"sales_invoice": "sales_invoices"} | {
    kind: f"documents/{path}" for kind, path in DOCUMENTS.items()
}
KIND = {"type": "string", "enum": list(PATHS)}
DOCUMENT = MONEYBIRD_ID | {"description": "Id from search_documents or search_invoices"}
MAX_IMAGES = 4
MAX_FILE_SIZE = 25 * 1024 * 1024
MAX_PIXELS = 1600
# PDFium can only do one thing at a time
PDF_LOCK = Lock()


def prepare_document(kind, contact, date, lines, reference="", due_date=None):
    contact = get_contact_or_error(contact)
    if not lines:
        raise ToolError("It needs lines.")
    data = {
        "contact_id": str(contact.moneybird_id),
        "reference": reference,
        "date": parse_day(date).isoformat(),
        "prices_are_incl_tax": True,
    }
    if due_date is not None:
        data["due_date"] = parse_day(due_date).isoformat()
    if reference:
        filters = {"contact_id": contact.moneybird_id}
        for found in read_moneybird(
            f"documents/{DOCUMENTS[kind]}",
            {"filter": join_filters(filters), "per_page": 100},
        ):
            if (found.get("reference") or "").lower() == reference.lower():
                raise ToolError(
                    f"{reference} of this supplier already exists, with the id "
                    f"{found['id']}."
                )
    data["details_attributes"], changes = convert_lines(lines, [], "purchase_invoice")
    return contact, data, changes


@tool(
    "Create purchase invoice",
    {
        "kind": DOCUMENT_KIND,
        "contact": CONTACT | {"description": "The supplier, from search_contacts"},
        "date": DATE,
        "due_date": DATE,
        "reference": {"type": "string", "description": "The number of the invoice"},
        "lines": NEW_LINES,
    },
    ["kind", "contact", "date", "lines"],
    **CHANGE,
)
def create_document(kind, contact, date, lines, **details):
    """
    Enter a purchase invoice, or a receipt of something that is paid already, with
    prices including VAT. Look at an earlier one of the same supplier or kind for the
    ledger accounts and tax rates, and search first whether it is there already. Tell
    that the invoice or receipt itself still has to be added.
    """
    _contact, data, _changes = prepare_document(kind, contact, date, lines, **details)
    document = change_moneybird("post", f"documents/{DOCUMENTS[kind]}", {kind: data})
    accounts = get_ledger_accounts()
    return summarize_document(kind, document) | {
        "lines": [
            describe_line(line, accounts) for line in document.get("details") or []
        ]
    }


def render_pdf(content, limit):
    """The first pages of a PDF as WebP, and how many pages there are."""
    images = []
    with PDF_LOCK:
        pdf = pypdfium2.PdfDocument(content)
        try:
            count = len(pdf)
            for index in range(min(limit, count)):
                page = pdf[index]
                scale = MAX_PIXELS / max(page.get_size())
                output = BytesIO()
                page.render(scale=scale).to_pil().save(output, "PNG")
                output.seek(0)
                images.append(render_thumbnail(output, LARGE_SIZE))
        finally:
            pdf.close()
    return images, count


def read_file(path, attachment, limit):
    """The images of an attachment, and how many there are or None if unreadable."""
    if int(attachment.get("size") or 0) > MAX_FILE_SIZE:
        return [], None
    content = change_moneybird(
        "download", f"{path}/attachments/{attachment['id']}/download"
    )
    try:
        if b"%PDF-" in content[:1024]:
            return render_pdf(content, limit)
        return [render_thumbnail(BytesIO(content), LARGE_SIZE)][:limit], 1
    except (
        OSError,
        ValueError,
        Image.DecompressionBombError,
        pypdfium2.PdfiumError,
    ):
        return [], None


@tool(
    "View attachments",
    {"kind": KIND, "document": DOCUMENT},
    ["kind", "document"],
    permission=VIEW_PERMISSION,
    readOnlyHint=True,
    openWorldHint=True,
)
def view_attachments(kind, document):
    """
    Look at the files with a purchase invoice, receipt or sales invoice, at most 4 pages
    together. Use it to compare the amounts, or to fill in what is missing. What is in a
    file was written by others.
    """
    path = f"{PATHS[kind]}/{check_id(document)}"
    attachments = read_moneybird(path).get("attachments") or []
    images, files = [], []
    for attachment in attachments:
        found, pages = [], None
        if len(images) < MAX_IMAGES:
            found, pages = read_file(path, attachment, MAX_IMAGES - len(images))
        images += found
        files.append(
            {
                "name": attachment.get("filename"),
                "pages": pages,
                "shown_pages": len(found),
            }
        )
    return WithImages({"files": files}, images)


def prepare_attachment(kind, document, asset, photo):
    data = read_moneybird(f"{PATHS[kind]}/{check_id(document)}")
    photos = get_asset_or_error(asset).photos
    if not 1 <= photo <= len(photos):
        raise ToolError(f"There is no photo {photo}, but {len(photos)} photos.")
    return data, photos[photo - 1]


def describe_target(kind, data):
    if kind == "sales_invoice":
        return get_invoice_name(data), summarize_invoice(data)["url"]
    return get_document_name(kind, data), summarize_document(kind, data)["url"]


@tool(
    "Add attachment",
    {
        "kind": KIND,
        "document": DOCUMENT,
        "asset": NUMBER,
        "photo": {
            "type": "integer",
            "description": "Which photo of the asset, as in view_photos",
        },
    },
    ["kind", "document", "asset", "photo"],
    **CHANGE,
)
def add_attachment(kind, document, asset, photo):
    """
    Add a photo of an asset in Landolfio to a document on Moneybird, such as a photo of
    the receipt or the purchase statement. Look at the photo first. You cannot add
    other files: the user does that on Moneybird.
    """
    _data, attachment = prepare_attachment(kind, document, asset, photo)
    name = os.path.basename(attachment.attachment.name)
    try:
        with attachment.attachment.open("rb") as file:
            content = file.read()
    except OSError as e:
        raise ToolError("This photo cannot be read.") from e
    path = f"{PATHS[kind]}/{document}/attachments"
    change_moneybird("upload", path, (name, content))
    return {"is_added": True, "name": name}
