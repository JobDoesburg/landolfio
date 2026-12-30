"""What Claude can do with the assets, with the same filters and forms as the website."""

import json
from dataclasses import dataclass
from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import QueryDict

from accounting.models.contact import Contact
from inventory.models.asset import Asset, AssetStates
from inventory.models.asset_property import AssetProperty
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.location import get_location_tree
from inventory.models.remarks import Remark
from inventory.models.status_type import get_status_labels, get_status_tree
from inventory.numbers import find_asset_by_number
from inventory.services import set_property_value
from inventory_frontend.filters import SORT_OPTIONS, AssetFilter
from inventory_frontend.forms import AssetForm, StatusChangeForm
from inventory_frontend.queries import WARNINGS, with_holder
from inventory_frontend.search import find_contacts
from inventory_frontend.views.assets import get_timeline

INSTRUCTIONS = (
    "Landolfio is the inventory of VOF Doesburg, which rents out and sells string "
    "instruments. An asset is an instrument or a bow, and people know it by its number, "
    "such as C12. Categories, sizes, collections, locations and properties are set by "
    "id or slug: call get_options first to find them. Use the language of the user; the "
    "data is in Dutch."
)
PAGE_SIZE = 25
MAX_CONTACTS = 10
JSON_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}
TOOLS = {}


class ToolError(Exception):
    """Something that Claude can solve, or has to tell the user."""


@dataclass
class Tool:
    function: callable
    definition: dict


def tool(title, properties, required=(), **annotations):
    """Offer a function to Claude, with its docstring as the description."""

    def decorator(function):
        TOOLS[function.__name__] = Tool(
            function,
            {
                "name": function.__name__,
                "title": title,
                "description": " ".join(function.__doc__.split()),
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": list(required),
                    "additionalProperties": False,
                },
                "annotations": {
                    "title": title,
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "openWorldHint": False,
                    **annotations,
                },
            },
        )
        return function

    return decorator


def check_value(name, value, schema):
    """Check a value against the parts of JSON Schema that the tools use."""
    types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    is_valid = any(
        isinstance(value, JSON_TYPES[json_type])
        and (json_type == "boolean" or not isinstance(value, bool))
        for json_type in types
    )
    if not is_valid:
        raise ToolError(f"{name} has to be of type {' or '.join(types)}.")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(f"{name} has to be one of: {', '.join(schema['enum'])}.")
    if isinstance(value, list) and "items" in schema:
        for item in value:
            check_value(name, item, schema["items"])
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", ()):
            if key not in value:
                raise ToolError(f"{key} is required.")
        for key, item in value.items():
            item_schema = properties.get(key, schema["additionalProperties"])
            if not item_schema:
                raise ToolError(f"Unknown argument: {key}.")
            check_value(key, item, item_schema)


def call_tool(name, arguments):
    check_value("arguments", arguments, TOOLS[name].definition["inputSchema"])
    result = TOOLS[name].function(**arguments)
    return json.dumps(result, cls=DjangoJSONEncoder, ensure_ascii=False)


NUMBER = {"type": "string", "description": "The number of the asset, such as C12"}
IDS = {"type": "array", "items": {"type": "integer"}}
PROPERTY_VALUES = {
    "type": "object",
    "description": "Values by the slug of the property; an empty value removes it",
    "additionalProperties": {"type": ["string", "number"]},
}
DATE = {"type": "string", "description": "YYYY-MM-DD"}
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


def raise_form_errors(form):
    if form.is_valid():
        return
    raise ToolError(
        " ".join(
            f"{name}: {error}" if name != "__all__" else error
            for name, errors in form.errors.items()
            for error in errors
        )
    )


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
    details = {"kind": event["kind"], "date": event["date"]}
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
        "photo_count": len(asset.photos),
        "properties": {
            value.property.slug: value.get_formatted_value() for value in values
        },
        "timeline": [describe_event(event) for event in get_timeline(asset)],
    }


@tool("Options for assets", {}, readOnlyHint=True)
def get_options():
    """
    The categories, sizes, collections, locations, statuses and properties that exist,
    with the ids and slugs that the other tools need.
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
        "assets": summarize_assets(assets[start : start + PAGE_SIZE]),
    }


@tool("View asset", {"number": NUMBER}, ["number"], readOnlyHint=True)
def get_asset(number):
    """
    Everything about one asset: its details, properties, value, who has it, and the
    timeline with status changes, remarks and tickets.
    """
    return describe_asset(get_asset_or_error(number))


@tool(
    "Search contacts",
    {"query": {"type": "string", "description": "A part of the name or company"}},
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
    Add a new asset. The purchase date is today if it is not given. This does not add it
    to Moneybird.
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
            "description": "Only for an asset that is not ours",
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
    Add a status change to an asset, for example when it is handed out, returned, sold or
    repaired. An asset that leaves loses its location. This changes nothing on Moneybird:
    say so when an asset on Moneybird is sold or amortized.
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
