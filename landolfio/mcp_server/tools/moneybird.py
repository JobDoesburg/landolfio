"""What Claude can do with assets in the bookkeeping, just like the website."""

from inventory.models.asset import DISPOSAL_BY_STATUS
from inventory.services import link_to_moneybird as link
from mcp_server.tools.assets import NUMBER, describe_asset, get_asset_or_error
from mcp_server.tools.base import ToolError, tool


def raise_moneybird_error(error):
    if isinstance(error, ValueError):
        raise ToolError(str(error)) from error
    raise ToolError(
        f"Moneybird gave an error: {error}. Check there whether it was processed before "
        "you try again."
    ) from error


@tool("Add to Moneybird", {"number": NUMBER}, ["number"], openWorldHint=True)
def add_to_moneybird(number):
    """
    Create an asset in the bookkeeping on Moneybird. It needs a purchase date and a
    purchase value, which cannot be changed here anymore afterwards.
    """
    asset = get_asset_or_error(number)
    try:
        asset.create_on_moneybird()
    except Exception as e:
        raise_moneybird_error(e)
    return describe_asset(asset)


@tool(
    "Process disposal on Moneybird",
    {"number": NUMBER},
    ["number"],
    destructiveHint=True,
    openWorldHint=True,
)
def dispose_on_moneybird(number):
    """
    Book off an asset on Moneybird that is sold or amortized, which cannot be undone
    here. This uses the date and the comments of its status, so change the status first.
    """
    asset = get_asset_or_error(number)
    reason = DISPOSAL_BY_STATUS.get(asset.current_status)
    status_change = (
        asset.status_changes.filter(new_status=asset.current_status)
        .order_by("-status_date", "-created_at")
        .first()
    )
    if reason is None or status_change is None:
        raise ToolError("Change the status to sold or amortized first.")
    if asset.is_disposed:
        raise ToolError("The asset is already disposed on Moneybird.")
    try:
        asset.dispose_on_moneybird(
            reason, status_change.status_date, status_change.comments.strip()
        )
    except Exception as e:
        raise_moneybird_error(e)
    return describe_asset(asset)


def get_linked_asset(number):
    asset = get_asset_or_error(number)
    if not asset.moneybird_asset_id:
        raise ToolError("The asset is not linked to Moneybird.")
    return asset


@tool(
    "Refresh from Moneybird",
    {"number": NUMBER},
    ["number"],
    idempotentHint=True,
    openWorldHint=True,
)
def refresh_from_moneybird(number):
    """Take over the value and the disposal that Moneybird has now for an asset."""
    asset = get_linked_asset(number)
    if asset.refresh_from_moneybird() is None:
        if asset.moneybird_asset_id:
            raise ToolError("Moneybird could not be reached.")
        return {
            "warning": "It no longer exists on Moneybird, so the link is removed."
        } | describe_asset(asset)
    return describe_asset(asset)


@tool(
    "Link to Moneybird",
    {
        "number": NUMBER,
        "moneybird_id": {
            "type": "string",
            "description": "The id at the end of the URL of the asset on Moneybird",
        },
    },
    ["number", "moneybird_id"],
    destructiveHint=True,
    openWorldHint=True,
)
def link_to_moneybird(number, moneybird_id):
    """
    Link an asset to one that already exists on Moneybird, and take over the purchase
    value and date from there. Nothing changes on Moneybird.
    """
    asset = get_asset_or_error(number)
    if asset.moneybird_asset_id:
        raise ToolError("The asset is already linked to Moneybird: unlink it first.")
    try:
        is_refreshed = link(asset, moneybird_id)
    except ValueError as e:
        raise ToolError(str(e)) from e
    result = {}
    if not is_refreshed:
        result["warning"] = "Linked, but the details could not be retrieved yet."
    return result | describe_asset(asset)


@tool(
    "Unlink from Moneybird",
    {"number": NUMBER},
    ["number"],
    destructiveHint=True,
)
def unlink_from_moneybird(number):
    """
    Remove the link between an asset and Moneybird, when it is linked to the wrong one.
    The asset stays on Moneybird, and is not linked again automatically.
    """
    asset = get_linked_asset(number)
    asset.unlink_from_moneybird(keep_apart=True)
    return describe_asset(asset)
