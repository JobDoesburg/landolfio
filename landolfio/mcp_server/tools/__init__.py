"""What Claude can do in Landolfio."""

from mcp_server.tools import (
    assets,
    invoices,
    moneybird,
    notes,
    photos,
    problems,
    tickets,
)
from mcp_server.tools.base import TOOLS, ToolError, call_tool

__all__ = ["INSTRUCTIONS", "TOOLS", "ToolError", "call_tool"]

INSTRUCTIONS = (
    "Landolfio is the inventory of VOF Doesburg, which rents out and sells string "
    "instruments. An asset is an instrument or a bow, and people know it by its number, "
    "such as C12. A ticket is something that has to be done, often for a customer. "
    "Categories, sizes, collections, locations, properties, ticket types and users are "
    "set by id or slug: call get_options first to find them. Moneybird is the "
    "bookkeeping: only change something there when the user wants that. Use the language "
    "of the user; the data is in Dutch.\n\n"
    "How renting works: a customer registers with a form, which becomes a ticket of the "
    "kind renter, and takes an instrument along. Until a colleague processes that, the "
    "status is issued_unprocessed. Then it becomes issued_rent, with the customer, and "
    "a subscription on Moneybird gets the numbers of the assets in its reference. So a "
    "running subscription and the status issued_rent belong together. When the asset "
    "comes back, its status changes and the subscription has to be stopped. The status "
    "issued_loan is for lending out, which needs no subscription.\n\n"
    "Each asset is in a collection, which says whose it is: of the business, private, or "
    "of others, such as in consignment. Only assets of the business belong on Moneybird. "
    "Amortized means written off and out of use, and that or sold is archived."
)
