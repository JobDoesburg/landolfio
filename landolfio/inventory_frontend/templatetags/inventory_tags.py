from decimal import Decimal

from django import template
from django.template.defaultfilters import floatformat
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.http import urlencode
from django.utils.text import capfirst

from inventory.models.asset import AssetStates
from inventory.models.collection import Ownership
from inventory.models.status_type import StatusType

register = template.Library()

STATUS_TINTS = {AssetStates.SOLD: "sold", AssetStates.AMORTIZED: "amortized"}
OWNERSHIP_ICONS = {
    Ownership.PRIVATE: "far fa-star",
    Ownership.OTHERS: "fas fa-user-tag",
}


def get_status_types(request):
    if not hasattr(request, "status_types_by_slug"):
        request.status_types_by_slug = {s.slug: s for s in StatusType.objects.all()}
    return request.status_types_by_slug


@register.simple_tag(takes_context=True)
def status_badge(context, slug):
    """Render the badge of a status, in the colors of its status type."""
    if not slug:
        return ""
    status_type = get_status_types(context["request"]).get(slug)
    label = dict(AssetStates.choices).get(slug, slug)
    if status_type is None:
        return format_html('<span class="badge text-bg-primary">{}</span>', label)
    return format_html(
        '<span class="badge status-badge" style="background-color: {}; color: {}">{}</span>',
        status_type.background_color,
        status_type.text_color,
        status_type.label,
    )


@register.simple_tag(takes_context=True)
def status_color(context, slug):
    status_type = get_status_types(context["request"]).get(slug)
    return status_type.background_color if status_type else "#adb5bd"


@register.simple_tag(takes_context=True)
def status_name(context, slug):
    status_type = get_status_types(context["request"]).get(slug)
    label = status_type.label if status_type else dict(AssetStates.choices).get(slug)
    return format_html(
        '<span class="status-name"><span class="status-dot" style="background-color: {}">'
        '</span><span class="first-upper d-inline-block">{}</span></span>',
        status_color(context, slug),
        label,
    )


def get_ownership_marker(collection):
    """How to mark instruments that are not of the business, or None if they are."""
    ownership = collection.ownership
    if ownership not in OWNERSHIP_ICONS:
        return None
    return {
        "kind": ownership.value,
        "label": str(ownership.label),
        "icon": OWNERSHIP_ICONS[ownership],
    }


def get_asset_markers(asset):
    """The small icons after the number of an asset that is not a regular one."""
    markers = [get_ownership_marker(asset.collection)]
    if asset.current_status == AssetStates.SOLD:
        label = capfirst(AssetStates.SOLD.label)
        markers.append({"kind": "sold", "label": label, "icon": "fas fa-tag"})
    return [marker for marker in markers if marker]


def render_markers(markers):
    return format_html_join(
        " ",
        '<i class="{0} marker-icon is-{1}" role="img" title="{2}" aria-label="{2}"></i>',
        ((marker["icon"], marker["kind"], marker["label"]) for marker in markers),
    )


@register.simple_tag
def asset_markers(asset):
    return render_markers(get_asset_markers(asset))


@register.simple_tag
def ownership_icon(collection):
    marker = get_ownership_marker(collection)
    return render_markers([marker] if marker else [])


@register.simple_tag
def asset_tint(asset):
    """The classes that give an asset a slightly different background, if it needs one."""
    ownership = asset.collection.ownership
    tint = STATUS_TINTS.get(asset.current_status) or (
        ownership.value if ownership in OWNERSHIP_ICONS else ""
    )
    return f"tint tint-{tint}" if tint else ""


@register.simple_tag
def asset_url(asset, list_query=None):
    """URL of an asset, remembering the list from which it was opened."""
    url = reverse("inventory_frontend:detail", args=[asset.pk])
    if list_query is None:
        return url
    return f"{url}?{urlencode({'list': list_query})}"


@register.filter
def euros(value):
    """An amount in euros, with the minus before the currency symbol."""
    amount = Decimal(value or 0)
    return f"{'− ' if amount < 0 else ''}€{floatformat(abs(amount), '2g')}"


@register.simple_tag
def property_value(asset, prop):
    """The formatted value of a property of an asset with prefetched values."""
    for value in asset.property_values.all():
        if value.property_id == prop.pk:
            return value.get_formatted_value()
    return ""


@register.simple_tag(takes_context=True)
def sort_header(context, key, label):
    """A column title that sorts the list, or reverses the current sorting."""
    current = context["filter"].sort
    params = context["request"].GET.copy()
    params.pop("page", None)
    params["sort"] = f"-{key}" if current == key else key
    icons = {key: "fa-arrow-up", f"-{key}": "fa-arrow-down"}
    icon = (
        format_html(' <i class="fas {} small"></i>', icons[current])
        if current in icons
        else ""
    )
    return format_html('<a href="?{}">{}{}</a>', params.urlencode(), label, icon)
