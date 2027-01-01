"""Which page somebody looks at, and the pages that the assistant can open."""

from urllib.parse import urlsplit

from django.conf import settings
from django.urls import Resolver404, resolve, reverse

from inventory.models.asset import Asset
from mcp_server.tools.base import ToolError
from tickets.models import Ticket

PAGES = {
    "dashboard": "Overview",
    "changes": "Everything that was added, changed or removed, and by whom",
    "in_house": "Assets that are in house",
    "others": "Assets of others",
    "list": "Inventory; search_assets gives the URL with filters",
    "locations": "Locations",
    "hand_out": "Hand out an asset to a customer",
    "rentals": "Registrations of renters that have to be processed",
    "handed_out": "Assets that are handed out without a registration",
    "tickets": "Tickets; search_tickets gives the URL with filters",
    "workshop": "Workshop, with the assets that are being repaired",
    "purchases": "Purchases",
    "sales": "Sales",
    "photos": "Take photos",
    "create": "Form for a new asset",
}
DETAIL_PAGES = {
    "detail",
    "update",
    "photo_session",
    "ticket_detail",
    "ticket_update",
    "location_detail",
    "purchase_detail",
    "sale_detail",
}
NAMESPACE = "inventory_frontend"
OPEN_PAGE = {
    "name": "open_page",
    "description": "Open a page of Landolfio for the user, when they ask to go somewhere "
    "or when a list says more than you can. Do this last, because the page changes when "
    "you are done. Do not open the page that they are already looking at.",
    "input_schema": {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The URL that another tool gave, or one of the pages in "
                "the instructions",
            }
        },
        "required": ["url"],
        "additionalProperties": False,
    },
}


def describe_pages():
    lines = [
        f"{reverse(f'{NAMESPACE}:{name}')}: {description}"
        for name, description in PAGES.items()
    ]
    return "\n".join(
        [
            *lines,
            f"{reverse('assistant:problems')}: Problems",
            f"{reverse('assistant:memory')}: What the assistant learned",
        ]
    )


def find_page(url):
    """The path and the page of a URL, or None if it is not a page of Landolfio."""
    parts = urlsplit(url)
    base = urlsplit(settings.BASE_URL)
    if (parts.scheme or parts.netloc) and parts[:2] != base[:2]:
        return None
    if not parts.path.startswith("/") or parts.path.startswith("//"):
        return None
    try:
        match = resolve(parts.path)
    except Resolver404:
        return None
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    return path, match


def open_page(url):
    """Check whether a page can be opened, and give the path."""
    found = find_page(url)
    if found:
        path, match = found
        allowed = {f"{NAMESPACE}:{name}" for name in (*PAGES, *DETAIL_PAGES)}
        if match.view_name in allowed | {"assistant:problems", "assistant:memory"}:
            return path
    raise ToolError("This is not a page that can be opened.")


def describe_page(url):
    """What somebody is looking at, for Claude."""
    found = find_page(url)
    if not found:
        return "unknown"
    path, match = found
    pk = match.kwargs.get("pk")
    if match.namespace == NAMESPACE and pk:
        if match.url_name.startswith("ticket"):
            ticket = Ticket.objects.filter(pk=pk).first()
            state = "closed" if ticket and ticket.closed else "open"
            return f"{path} (ticket {pk}, {state})" if ticket else path
        asset = Asset.objects.filter(pk=pk).first() if "uuid" in match.route else None
        if asset:
            return f"{path} (asset {asset.name}, {asset.current_status})"
    return f"{path} ({match.url_name})"
