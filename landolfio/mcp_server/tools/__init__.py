"""What Claude can do in Landolfio."""

from mcp_server.tools import (
    assets,
    bookkeeping,
    customers,
    invoices,
    moneybird,
    moneybird_changes,
    moneybird_contacts,
    moneybird_documents,
    notes,
    photos,
    problems,
    tickets,
)
from mcp_server.tools.background import BACKGROUND
from mcp_server.tools.base import TOOLS, ToolError, call_tool

__all__ = ["INSTRUCTIONS", "TOOLS", "ToolError", "call_tool"]

INSTRUCTIONS = (
    "Landolfio is the inventory of VOF Doesburg, which rents out and sells string "
    "instruments. An asset is an instrument or a bow, and people know it by its number, "
    "such as C12. A ticket is something that has to be done, often for a customer. "
    "Categories, sizes, collections, locations, properties, ticket types and users are "
    "set by id or slug: call get_options first to find them. Moneybird is the "
    "bookkeeping: only change something there when the user wants that. Use the language "
    "of the user; the data is in Dutch.\n\n" + BACKGROUND
)
