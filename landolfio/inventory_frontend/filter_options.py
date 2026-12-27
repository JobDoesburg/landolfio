"""What can be chosen in the filters of the list, and what was chosen."""

from django.utils.formats import date_format, number_format
from django.utils.translation import gettext as _

from inventory.models.asset_property import AssetPropertyType
from inventory.models.category import Size
from inventory.models.collection import Collection
from inventory_frontend.queries import WARNINGS, get_families


def get_facets(asset_filter):
    """The filter options, with how many assets each of them would give."""
    categories = [category for family in get_families().values() for category in family]
    category = _get_facet(
        asset_filter, "category", _("Category"), categories, asset_filter.categories
    )
    size = _get_facet(
        asset_filter, "size", _("Size"), Size.objects.all(), asset_filter.sizes
    )
    location = _get_location_facet(asset_filter)
    if asset_filter.public:
        return [category, size, location]
    return [
        category,
        size,
        _get_status_facet(asset_filter),
        location,
        _get_facet(
            asset_filter,
            "collection",
            _("Collection"),
            Collection.objects.all(),
            asset_filter.collections,
        ),
    ]


def _describe_facet(name, label, options):
    return {
        "name": name,
        "label": label,
        "selected": sum(option["checked"] for option in options),
        "options": options,
    }


def _get_facet(asset_filter, name, label, objects, selected):
    counts = asset_filter.count(name, name)
    options = [
        {
            "value": obj.pk,
            "label": str(obj),
            "count": counts.get(obj.pk, 0),
            "checked": obj.pk in selected,
            "collection": obj if name == "collection" else None,
        }
        for obj in objects
    ]
    return _describe_facet(name, label, options)


def _get_status_facet(asset_filter):
    counts = asset_filter.count("status", "effective_status")

    def describe(item, group=None):
        return {
            "value": item.slug,
            "label": item.short_label,
            "full_label": item.label,
            "count": sum(counts.get(slug, 0) for slug in item.slugs),
            "checked": item.slug in asset_filter.selected_statuses,
            "color": item.background_color,
            "group": group.slug if group else "",
            "is_group": bool(item.children),
            "depth": 1 if group else 0,
        }

    options = []
    for item in asset_filter.status_tree:
        options.append(describe(item))
        options += [describe(status, group=item) for status in item.children]
    return _describe_facet("status", _("Status"), options)


def _get_location_facet(asset_filter):
    counts = asset_filter.count("location", "location")
    options = [
        {
            "value": location.pk,
            "label": location.name,
            "count": sum(counts.get(pk, 0) for pk in location.descendant_ids),
            "checked": location.pk in asset_filter.locations,
            "depth": location.depth,
        }
        for location in asset_filter.location_tree
    ]
    return _describe_facet("location", _("Location"), options)


def get_chips(asset_filter):
    """The active filters, as labels that can be removed one by one."""
    chips = []
    for name, value, label in _get_active(asset_filter):
        params = asset_filter.params.copy()
        params.pop("page", None)
        values = [v for v in params.getlist(name) if v != str(value)]
        params.setlist(name, values)
        if not values:
            del params[name]
        chips.append(
            {
                "name": name,
                "value": str(value),
                "label": label,
                "querystring": params.urlencode(),
            }
        )
    return chips


def _get_active(asset_filter):
    """Yield the name and the value of every active filter, and what it is called."""
    if asset_filter.query:
        yield "q", asset_filter.params["q"], f"“{asset_filter.query}”"
    for facet in asset_filter.facets:
        checked = [option for option in facet["options"] if option["checked"]]
        groups = [option["value"] for option in checked if option.get("is_group")]
        for option in checked:
            if option.get("group") not in groups:
                label = option.get("full_label") or option["label"]
                yield facet["name"], option["value"], label
    for warning in asset_filter.warnings:
        yield "warning", warning, str(WARNINGS[warning])
    for name, label in _get_active_limits(asset_filter):
        yield name, asset_filter.params[name], label
    for prop in asset_filter.properties:
        if prop.property_type != AssetPropertyType.NUMBER:
            for value in prop.current_values:
                yield prop.slug, value, f"{prop.name}: {value}"


def _get_active_limits(asset_filter):
    """Yield the name and the label of the active filters that have only one value."""
    if asset_filter.min_value is not None:
        price = number_format(asset_filter.min_value, force_grouping=True)
        yield "min_value", _("From €%(price)s") % {"price": price}
    if asset_filter.max_value is not None:
        price = number_format(asset_filter.max_value, force_grouping=True)
        yield "max_value", _("Up to €%(price)s") % {"price": price}
    if asset_filter.holder:
        yield "holder", str(asset_filter.holder)
    if asset_filter.status_since_from:
        day = date_format(asset_filter.status_since_from, "d-m-Y")
        label = _("Status since %(date)s or later") % {"date": day}
        yield "status_since_from", label
    if asset_filter.status_since_to:
        day = date_format(asset_filter.status_since_to, "d-m-Y")
        label = _("Status since %(date)s or earlier") % {"date": day}
        yield "status_since_to", label
    if asset_filter.min_months:
        months = asset_filter.min_months
        label = _("Owned for %(months)s months or longer") % {"months": months}
        yield "min_months", label
    for prop in asset_filter.properties:
        if prop.property_type != AssetPropertyType.NUMBER:
            continue
        unit = f" {prop.unit}" if prop.unit else ""
        if prop.current_min is not None:
            yield f"{prop.slug}_min", f"{prop.name} ≥ {prop.current_min}{unit}"
        if prop.current_max is not None:
            yield f"{prop.slug}_max", f"{prop.name} ≤ {prop.current_max}{unit}"
