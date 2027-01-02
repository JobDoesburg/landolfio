"""What Claude can do with assets, with the same filters and forms as the website."""

from datetime import date

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import QueryDict
from django.urls import reverse

from accounting.models.contact import Contact
from inventory.models.asset import Asset, AssetStates
from inventory.models.asset_property import AssetProperty
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.location import get_location_tree
from inventory.models.purchase import Purchase
from inventory.models.remarks import Remark
from inventory.models.status_type import get_status_labels, get_status_tree
from inventory.numbers import find_asset_by_number, suggest_numbers
from inventory.purchasing import get_used_numbers
from inventory.services import set_property_value
from inventory.subscriptions import get_not_stopped
from inventory_frontend.filters import SORT_OPTIONS, AssetFilter
from inventory_frontend.forms import AssetForm, StatusChangeForm
from inventory_frontend.queries import WARNINGS, with_holder
from inventory_frontend.rental_file import get_rental
from inventory_frontend.search import find_contacts
from inventory_frontend.views.assets import get_timeline
from mcp_server.tools.base import DATE, IDS, ToolError, raise_form_errors, tool
from tickets.models import TicketType

PAGE_SIZE = 25
MAX_CONTACTS = 10
NUMBER = {"type": "string", "description": "The number of the asset, such as C12"}
PROPERTY_VALUES = {
    "type": "object",
    "description": "Values by the slug of the property; an empty value removes it",
    "additionalProperties": {"type": ["string", "number"]},
}
PRICE = {"type": ["number", "null"]}
DETAILS = {
    "category": {"type": "integer"},
    "size": {"type": ["integer", "null"]},
    "collection": {"type": "integer"},
    "description": {
        "type": "string",
        "description": "Such as the brand, or the number that the owner uses",
    },
    "location": {
        "type": ["integer", "null"],
        "description": "Only for an asset that is in house",
    },
    "location_nr": {"type": ["integer", "null"]},
    "listing_price": PRICE | {"description": "The price in euros"},
    "purchase_value_asset": PRICE | {"description": "Purchase value in euros"},
    "start_date": DATE | {"description": "Purchase date, YYYY-MM-DD"},
    "is_margin_asset": {"type": "boolean"},
    "properties": PROPERTY_VALUES,
}


def get_asset_or_error(number):
    asset = find_asset_by_number(number)
    if asset is None:
        raise ToolError(f"There is no asset with the number {number}.")
    return with_holder(Asset.objects.all()).get(pk=asset.pk)


def summarize_assets(assets):
    """The most important details of assets that have their holder."""
    assets = list(assets.select_related("category", "size", "collection"))
    holders = Contact.objects.in_bulk({a.holder_id for a in assets if a.holder_id})
    locations = {location.pk: str(location) for location in get_location_tree()}
    return [
        {
            "number": asset.name,
            "category": asset.category and asset.category.name_singular,
            "size": asset.size and asset.size.name,
            "description": asset.description,
            "status": asset.current_status,
            "status_since": asset.status_since,
            "holder": str(holders[asset.holder_id]) if asset.holder_id else None,
            "holder_id": asset.holder_id,
            "location": locations.get(asset.location_id),
            "location_nr": asset.location_nr,
            "collection": asset.collection.name,
            "listing_price": asset.listing_price,
            "url": f"{settings.BASE_URL}{asset.get_absolute_url()}",
        }
        for asset in assets
    ]


def describe_event(event):
    item = event["object"]
    details = {"kind": event["kind"], "id": item.pk, "date": event["date"]}
    if event["kind"] == "status":
        details |= {"status": item.new_status, "comments": item.comments}
    elif event["kind"] == "remark":
        details["remark"] = item.remark
    else:
        details |= {
            "type": item.ticket_type and item.ticket_type.name,
            "description": item.description,
            "closed": item.closed,
        }
    contact = getattr(item, "contact", None)
    if contact:
        details["contact"] = str(contact)
    return details


def describe_rental_of(asset):
    rental = get_rental(asset)
    if rental is None or not rental.is_relevant:
        return None
    found = (
        [rental.check_assets(), rental.check_subscription()] if rental.contact else []
    )
    return {
        "customer": rental.contact and str(rental.contact),
        "customer_id": rental.contact and rental.contact.pk,
        "since": rental.since,
        "returned_on": rental.returned_on,
        "found": [
            {"label": item.label, "state": item.state, "text": item.text}
            for item in found
        ],
    }


def describe_asset(asset):
    """Everything about one asset, after reading it again."""
    assets = with_holder(Asset.objects.filter(pk=asset.pk))
    asset = assets.get()
    values = asset.property_values.select_related("property")
    return summarize_assets(assets)[0] | {
        "owner_name": asset.owner_name,
        "purchase_value_asset": asset.purchase_value_asset,
        "start_date": asset.start_date,
        "is_margin_asset": asset.is_margin_asset,
        "current_value": asset.current_value,
        "is_on_moneybird": bool(asset.moneybird_asset_id),
        "moneybird_url": asset.moneybird_asset_url,
        "disposal": asset.disposal,
        "status_differs_from_moneybird": asset.has_status_warning,
        "photo_count": len(asset.photos),
        "properties": {
            value.property.slug: value.get_formatted_value() for value in values
        },
        "timeline": [describe_event(event) for event in get_timeline(asset)],
    }


@tool("Options", {}, readOnlyHint=True)
def get_options():
    """
    The categories, sizes, collections, locations, statuses, properties, ticket types and
    users that exist, with the ids and slugs that the other tools need.
    """
    labels = get_status_labels()
    return {
        "categories": list(Category.objects.values("id", "name")),
        "sizes": [
            {
                "id": size.pk,
                "name": size.name,
                "categories": [category.pk for category in size.categories.all()],
            }
            for size in Size.objects.prefetch_related("categories")
        ],
        "collections": [
            {"id": item.pk, "name": item.name, "ownership": item.ownership}
            for item in Collection.objects.all()
        ],
        "locations": [
            {"id": location.pk, "name": str(location)}
            for location in get_location_tree()
        ],
        "statuses": [
            {"slug": slug, "name": labels[slug]} for slug in AssetStates.values
        ],
        "status_groups": [
            {"slug": item.slug, "statuses": item.slugs}
            for item in get_status_tree()
            if item.children
        ],
        "properties": [
            {
                "slug": prop.slug,
                "name": prop.name,
                "type": prop.property_type,
                "unit": prop.unit,
                "options": prop.get_dropdown_options(),
                "categories": [category.pk for category in prop.categories.all()],
            }
            for prop in AssetProperty.objects.prefetch_related("categories")
        ],
        "ticket_types": list(
            TicketType.objects.filter(code_defined=False).values("id", "name")
        ),
        "users": [
            {"id": user.pk, "name": user.get_full_name() or user.get_username()}
            for user in get_user_model().objects.filter(is_active=True)
        ],
    }


@tool(
    "Search assets",
    {
        "query": {
            "type": "string",
            "description": "Words that all have to match, such as a number, a customer, "
            "a location, a remark or the value of a property",
        },
        "category": IDS,
        "size": IDS,
        "collection": IDS,
        "location": IDS | {"description": "Includes the locations inside these"},
        "status": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Slugs of statuses or status groups",
        },
        "warning": {
            "type": "array",
            "items": {"type": "string", "enum": list(WARNINGS)},
            "description": "Assets for which one of these things is not right",
        },
        "min_price": {"type": "number"},
        "max_price": {"type": "number"},
        "contact": {
            "type": "integer",
            "description": "Id of the contact who has the assets now",
        },
        "properties": {
            "type": "object",
            "description": "Values by the slug of the property. For a number, add _min "
            "or _max to the slug",
            "additionalProperties": {"type": ["string", "number"]},
        },
        "sort": {"type": "string", "enum": list(SORT_OPTIONS)},
        "page": {"type": "integer"},
    },
    readOnlyHint=True,
)
def search_assets(properties=None, page=1, **filters):
    """
    Find assets, 25 on a page, with the total count. Without a query, contact or status
    this leaves out the archived assets, such as those that are sold.
    """
    names = {
        "query": "q",
        "min_price": "min_value",
        "max_price": "max_value",
        "contact": "holder",
    }
    params = QueryDict(mutable=True)
    for name, value in filters.items():
        values = value if isinstance(value, list) else [value]
        params.setlist(names.get(name, name), [str(item) for item in values])
    known = {
        slug + suffix
        for slug in AssetProperty.objects.values_list("slug", flat=True)
        for suffix in ("", "_min", "_max")
    }
    for slug, value in (properties or {}).items():
        if slug not in known:
            raise ToolError(f"There is no property {slug}.")
        params[slug] = str(value)

    asset_filter = AssetFilter(params)
    unknown = set(asset_filter.statuses) - {
        slug for item in asset_filter.status_tree for slug in (item.slug, *item.slugs)
    }
    if unknown:
        raise ToolError(f"Unknown status: {', '.join(sorted(unknown))}.")
    if "contact" in filters and asset_filter.holder is None:
        raise ToolError("There is no contact with this id.")
    start = (max(page, 1) - 1) * PAGE_SIZE
    assets = asset_filter.assets()
    return {
        "count": assets.count(),
        "page": max(page, 1),
        "url": f"{settings.BASE_URL}{reverse('inventory_frontend:list')}"
        f"?{params.urlencode()}",
        "assets": summarize_assets(assets[start : start + PAGE_SIZE]),
    }


@tool("View asset", {"number": NUMBER}, ["number"], readOnlyHint=True)
def get_asset(number):
    """
    Everything about one asset: its details, properties, value, who has it, and the
    timeline with status changes, remarks and tickets. For an asset that is rented out,
    or of which the last rental is not arranged completely, it also has what was found
    about that rental. Look at the customer for the contract and the deposit.
    """
    asset = get_asset_or_error(number)
    return describe_asset(asset) | {"rental": describe_rental_of(asset)}


@tool(
    "Search contacts",
    {
        "query": {
            "type": "string",
            "description": "A part of the name, company or phone number",
        }
    },
    ["query"],
    readOnlyHint=True,
)
def search_contacts(query):
    """Find the id of a customer, to hand out an asset or to see what somebody has."""
    if len(query.strip()) < 2:
        raise ToolError("Use at least two characters.")
    return [
        {"id": contact.pk, "name": str(contact), "city": contact.city}
        for contact in find_contacts(query)[:MAX_CONTACTS]
    ]


def fill_in_form(asset, arguments):
    """The form for an asset, in which only these arguments are changed."""
    collection = Collection.objects.filter(pk=arguments.get("collection")).first()
    if collection and asset.pk:
        asset.collection = collection
    form = AssetForm(instance=asset)
    for name in arguments:
        if name not in form.fields:
            raise ToolError(f"{name} cannot be set for this asset, in its state now.")
        if form.fields[name].disabled:
            raise ToolError(f"{name}: {form.fields[name].help_text}")
    data = {name: form[name].value() for name in form.fields}
    if "location" in arguments:
        data["location_nr"] = None
    form = AssetForm(data | arguments, instance=asset)
    raise_form_errors(form)
    return form


def set_properties(asset, values):
    properties = {
        prop.slug: prop
        for prop in AssetProperty.objects.filter(categories=asset.category)
    }
    for slug, value in values.items():
        if slug not in properties:
            raise ToolError(f"This category has no property {slug}.")
        try:
            set_property_value(asset, properties[slug], str(value).strip())
        except ValidationError as e:
            raise ToolError(f"{slug}: {' '.join(e.messages)}") from e


@tool(
    "Suggest numbers",
    {name: {"type": "integer"} for name in ("category", "size", "collection")},
    ["category"],
    readOnlyHint=True,
)
def suggest_asset_numbers(category, size=None, collection=None):
    """
    The free numbers that a new asset of this kind probably gets, the most likely one
    first, with the last number of the same series.
    """
    found = []
    for model, pk in ((Category, category), (Size, size), (Collection, collection)):
        found.append(model.objects.filter(pk=pk).first())
        if pk is not None and found[-1] is None:
            raise ToolError(f"There is no {model._meta.model_name} with the id {pk}.")
    used = None if Purchase.is_on_trial() else get_used_numbers()
    return suggest_numbers(*found, used)


@tool(
    "Create asset",
    {
        "name": NUMBER | {"description": "The new number, such as C12"},
        "status": {"type": "string", "enum": AssetStates.values},
        **DETAILS,
    },
    ["name", "category", "collection", "status"],
)
def create_asset(status, properties=None, **details):
    """
    Add a new asset, with a number from suggest_asset_numbers if the user does not give
    one. The purchase date is today if it is not given. This does not add it
    to Moneybird: use add_to_moneybird for that.
    """
    with transaction.atomic():
        form = fill_in_form(Asset(), {"initial_status": status, **details})
        asset = form.save()
        form.add_initial_status()
        set_properties(asset, properties or {})
    return describe_asset(asset)


@tool(
    "Change asset",
    {
        "number": NUMBER,
        "name": {"type": "string", "description": "A new number for the asset"},
        "owner_name": {
            "type": "string",
            "description": "Only for an asset that is not ours, or together with a "
            "collection that is not ours",
        },
        **DETAILS,
    },
    ["number"],
    destructiveHint=True,
    idempotentHint=True,
)
def update_asset(number, properties=None, **details):
    """
    Change the details of an asset. What is not given stays the same. Use change_status
    for the status. A new number is also changed on Moneybird.
    """
    asset = get_asset_or_error(number)
    with transaction.atomic():
        form = fill_in_form(asset, details)
        asset = form.save()
        set_properties(asset, properties or {})
    result = {}
    if asset.moneybird_asset_id and "name" in form.changed_data:
        try:
            asset.update_on_moneybird()
        except Exception as e:
            result["warning"] = f"Saved, but updating Moneybird failed: {e}"
    return result | describe_asset(asset)


@tool(
    "Change status",
    {
        "number": NUMBER,
        "status": {"type": "string", "enum": AssetStates.values},
        "date": DATE | {"description": "YYYY-MM-DD, today if it is not given"},
        "contact": {
            "type": "integer",
            "description": "Id of the customer who gets the asset",
        },
        "location": DETAILS["location"] | {"type": "integer"},
        "location_nr": {"type": "integer"},
        "comments": {"type": "string"},
    },
    ["number", "status"],
    destructiveHint=True,
)
def change_status(
    number,
    status,
    date=None,  # pylint: disable=redefined-outer-name
    contact=None,
    location=None,
    location_nr=None,
    comments="",
):
    """
    Add a status change to an asset, for example when it is handed out, returned, sold
    or repaired. An asset that leaves loses its location. When it comes back, tell the
    user about the subscriptions without an end date, which may have to be stopped. This
    changes nothing on Moneybird: use dispose_on_moneybird for an asset on Moneybird
    that is sold or amortized.
    """
    asset = get_asset_or_error(number)
    if contact is not None and not Contact.objects.filter(pk=contact).exists():
        raise ToolError("There is no contact with this id.")
    form = StatusChangeForm(
        {
            "new_status": status,
            "status_date": date or today(),
            "contact_id": contact,
            "location": location,
            "location_nr": location_nr,
            "comments": comments,
        },
        assets=[asset],
    )
    raise_form_errors(form)
    result = {}
    if not form.apply(asset):
        result["warning"] = (
            "Added to the history, but the current status stays the same because there "
            "is a status change with a later date."
        )
    subscriptions = get_not_stopped(form.taken_back)
    if subscriptions:
        result["subscriptions_without_end_date"] = [
            {
                "id": item.pk,
                "contact": str(item.contact),
                "reference": item.reference,
                "start_date": item.start_date,
            }
            for item in subscriptions
        ]
    return result | describe_asset(asset)


def today():
    return date.today()


@tool(
    "Add remark",
    {"number": NUMBER, "remark": {"type": "string"}},
    ["number", "remark"],
)
def add_remark(number, remark):
    """Add a remark with the date of today to the timeline of an asset."""
    asset = get_asset_or_error(number)
    if not remark.strip():
        raise ToolError("The remark is empty.")
    Remark.objects.create(asset=asset, remark=remark.strip())
    return describe_asset(asset)


@tool(
    "Delete from timeline",
    {
        "number": NUMBER,
        "kind": {"type": "string", "enum": ["status", "remark"]},
        "id": {
            "type": "integer",
            "description": "The id of the status change or remark in the timeline",
        },
    },
    ["number", "kind", "id"],
    destructiveHint=True,
)
def delete_from_timeline(number, kind, id):  # pylint: disable=redefined-builtin
    """
    Delete a status change or a remark that was a mistake. The status of the asset is
    then that of the status change before it, but its location does not come back and
    nothing changes on Moneybird.
    """
    asset = get_asset_or_error(number)
    events = asset.status_changes if kind == "status" else asset.remarks
    event = events.filter(pk=id).first()
    if event is None:
        raise ToolError(f"There is no {kind} with the id {id} in this timeline.")
    event.delete()
    return describe_asset(asset)
