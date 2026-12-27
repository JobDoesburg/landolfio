from django.utils.translation import gettext as _

from inventory.models.asset import (
    ISSUED_STATES,
    REPAIR_STATES,
    STATES_WITH_LOCATION,
    AssetStates,
)
from inventory.models.status_type import get_status_choices, get_status_labels

ARCHIVED_STATES = (AssetStates.SOLD, AssetStates.AMORTIZED)
MAINTENANCE_STATES = (AssetStates.UNDER_REVIEW, *REPAIR_STATES)


def _build_option(status, label, group=""):
    return {
        "value": status,
        "label": label,
        "group": group,
        "has_location": not status or status in STATES_WITH_LOCATION,
        "is_disposal": status in ARCHIVED_STATES,
    }


def get_all_options():
    """Every status, in groups, and the choice to leave it as it is."""
    options = [_build_option("", _("No change"))]
    for value, label in get_status_choices():
        if isinstance(label, list):
            options += [_build_option(status, name, value) for status, name in label]
        else:
            options.append(_build_option(value, label))
    return options


def build_action(slug, label, icon, statuses, fields, status_labels=None):
    """Describe a form to change to one of the given statuses, or else to any status."""
    if statuses:
        labels = status_labels or get_status_labels()
        options = [_build_option(status.value, labels[status]) for status in statuses]
    else:
        options = get_all_options()
    return {
        "id": slug,
        "label": label,
        "icon": icon,
        "fields": fields,
        "options": options,
    }


def get_bulk_action():
    return build_action(
        "bulk-status",
        _("Change status"),
        "fa-exchange-alt",
        None,
        ["contact", "location"],
    )


def get_handed_out_actions():
    """What can be done with assets that were handed out, besides renting them out."""
    labels = get_status_labels()
    actions = [
        build_action(
            "rent",
            _("Rented out to a known customer"),
            "fa-handshake",
            [AssetStates.ISSUED_RENT],
            ["contact"],
            labels,
        ),
        build_action(
            "loan",
            _("Lent out"),
            "fa-handshake-angle",
            [AssetStates.ISSUED_LOAN],
            ["contact"],
            labels,
        ),
        build_action(
            "return",
            _("Back again"),
            "fa-rotate-left",
            [AssetStates.AVAILABLE, AssetStates.UNDER_REVIEW],
            ["location", "photos"],
            labels,
        ),
    ]
    return [action | {"slug": action["id"]} for action in actions]


def get_quick_actions(asset):
    """The status changes that make sense for the current status of an asset."""
    labels = get_status_labels()
    rent = build_action(
        "rent",
        _("Rent out"),
        "fa-handshake",
        [AssetStates.ISSUED_RENT, AssetStates.ISSUED_LOAN],
        ["contact"],
        labels,
    )
    take_back = build_action(
        "return",
        _("Take back"),
        "fa-rotate-left",
        [AssetStates.AVAILABLE, AssetStates.UNDER_REVIEW],
        ["location", "photos"],
        labels,
    )
    make_available = build_action(
        "available",
        _("Make available"),
        "fa-check",
        [AssetStates.AVAILABLE],
        ["location"],
        labels,
    )
    repair = build_action(
        "repair",
        _("To repair"),
        "fa-screwdriver-wrench",
        REPAIR_STATES,
        ["contact", "location"],
        labels,
    )
    sell = build_action(
        "sell",
        _("Sold"),
        "fa-tag",
        [AssetStates.SOLD],
        ["contact", "moneybird"],
        labels,
    )
    other = build_action(
        "other",
        _("Other..."),
        "fa-ellipsis",
        None,
        ["contact", "location", "moneybird"],
        labels,
    )

    if asset.current_status in ARCHIVED_STATES:
        return [other]
    if asset.current_status == AssetStates.ISSUED_UNPROCESSED:
        return [rent, take_back, sell, other]
    if asset.current_status in ISSUED_STATES:
        return [take_back, sell, other]
    if asset.current_status in MAINTENANCE_STATES:
        return [make_available, rent, sell, other]
    if asset.current_status == AssetStates.AVAILABLE:
        return [rent, repair, sell, other]
    return [make_available, rent, repair, sell, other]
