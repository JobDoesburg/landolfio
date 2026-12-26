from decimal import Decimal

from django import template
from django.template.defaultfilters import floatformat
from django.urls import reverse
from django.utils.html import format_html
from django.utils.http import urlencode

from inventory.models.asset import AssetStates
from inventory.models.collection import Ownership
from inventory.models.status_type import StatusType

register = template.Library()

OWNERSHIP_ICONS = {Ownership.PRIVATE: "fa-lock", Ownership.OTHERS: "fa-user-tag"}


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


def get_ownership_label(collection):
    """How to mark instruments that are not of the business, or None if they are."""
    ownership = collection.ownership
    if ownership not in OWNERSHIP_ICONS:
        return None
    return {
        "kind": ownership.value,
        "label": str(ownership.label),
        "icon": OWNERSHIP_ICONS[ownership],
    }


@register.simple_tag
def ownership_label(collection, text=""):
    """A subtle label for instruments that are private or of somebody else."""
    label = get_ownership_label(collection)
    if label is None:
        return ""
    return format_html(
        '<span class="ownership-label is-{}"><i class="fas {}"></i>{}</span>',
        label["kind"],
        label["icon"],
        text or label["label"],
    )


@register.simple_tag
def ownership_icon(collection):
    label = get_ownership_label(collection)
    if label is None:
        return ""
    return format_html(
        '<i class="fas {} ownership-icon is-{}"></i>', label["icon"], label["kind"]
    )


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
