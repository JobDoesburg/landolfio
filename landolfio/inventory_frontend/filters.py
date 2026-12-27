"""The filters of the list, read from the parameters of its URL."""

from datetime import date
from decimal import Decimal, InvalidOperation
from functools import cached_property

from dateutil.relativedelta import relativedelta
from django.db.models import (
    Case,
    Count,
    DecimalField,
    Exists,
    F,
    IntegerField,
    Max,
    Min,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Cast, Length, Substr, Upper
from django.http import QueryDict
from django.utils.dateparse import parse_date
from django.utils.translation import gettext_lazy

from accounting.models.contact import Contact
from inventory.models.asset import Asset, AssetStates
from inventory.models.asset_property import (
    AssetProperty,
    AssetPropertyType,
    AssetPropertyValue,
)
from inventory.models.location import get_location_tree
from inventory.models.status_type import StatusType, get_status_tree
from inventory.numbers import shorten_registration
from inventory_frontend.filter_options import get_chips, get_facets
from inventory_frontend.queries import (
    WARNINGS,
    warning_condition,
    with_current_status,
    with_holder,
)
from inventory_frontend.search import order_by_best_match, search_assets

SORT_OPTIONS = {
    "-created": gettext_lazy("Newest first"),
    "created": gettext_lazy("Oldest first"),
    "name": gettext_lazy("Name (A-Z)"),
    "-name": gettext_lazy("Name (Z-A)"),
    "price": gettext_lazy("Price (low-high)"),
    "-price": gettext_lazy("Price (high-low)"),
    "start_date": gettext_lazy("Purchase date (old-new)"),
    "-start_date": gettext_lazy("Purchase date (new-old)"),
    "status_since": gettext_lazy("Longest in current status"),
    "-status_since": gettext_lazy("Shortest in current status"),
    "location": gettext_lazy("Location"),
    "-location": gettext_lazy("Location (reversed)"),
    "status": gettext_lazy("Status"),
    "-status": gettext_lazy("Status (reversed)"),
}

RESERVED_PARAMETERS = {
    "q",
    "category",
    "size",
    "status",
    "location",
    "collection",
    "warning",
    "min_value",
    "max_value",
    "holder",
    "status_since_from",
    "status_since_to",
    "min_months",
    "sort",
    "page",
    "list",
}

PUBLIC_PARAMETERS = {
    "q",
    "category",
    "size",
    "location",
    "min_value",
    "max_value",
    "sort",
    "page",
}

PUBLIC_SORT_OPTIONS = ("-created", "price", "-price")

NUMBER_REGEX = r"^-?[0-9]{1,11}(\.[0-9]+)?$"


def parse_decimal(value):
    try:
        number = Decimal((value or "").strip().replace(",", "."))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


class AssetFilter:
    """
    Filters, sorts and counts assets based on the parameters of a list URL.

    A public filter only finds what customers may see, and ignores internal filters.
    """

    def __init__(self, params, public=False):
        self.public = public
        self.params = self._get_public_params(params) if public else params

    def _get_public_params(self, params):
        names = set(PUBLIC_PARAMETERS)
        for prop in self._properties:
            names |= {prop.slug, f"{prop.slug}_min", f"{prop.slug}_max"}
        allowed = QueryDict(mutable=True)
        for name in params:
            if name in names:
                allowed.setlist(name, params.getlist(name))
        return allowed

    def _values(self, name):
        return [value for value in self.params.getlist(name) if value.strip()]

    def _ids(self, name):
        return [
            int(value)
            for value in self._values(name)
            if value.isdecimal() and len(value) < 10
        ]

    @cached_property
    def query(self):
        return shorten_registration(self.params.get("q", "").strip())

    @cached_property
    def search_results(self):
        return list(
            search_assets(self.query, self.public)
            .order_by()
            .values_list("pk", flat=True)
        )

    @cached_property
    def categories(self):
        return self._ids("category")

    @cached_property
    def sizes(self):
        return self._ids("size")

    @cached_property
    def locations(self):
        return self._ids("location")

    @cached_property
    def collections(self):
        return self._ids("collection")

    @cached_property
    def statuses(self):
        return self._values("status")

    @cached_property
    def warnings(self):
        return [value for value in self._values("warning") if value in WARNINGS]

    @cached_property
    def min_value(self):
        return parse_decimal(self.params.get("min_value"))

    @cached_property
    def max_value(self):
        return parse_decimal(self.params.get("max_value"))

    @cached_property
    def min_months(self):
        value = self.params.get("min_months", "").strip()
        return int(value) if value.isdecimal() and 0 < int(value) <= 1200 else None

    @cached_property
    def holder(self):
        ids = self._ids("holder")
        return Contact.objects.filter(pk=ids[0]).first() if ids else None

    def _date(self, name):
        try:
            return parse_date(self.params.get(name, "").strip())
        except ValueError:
            return None

    @cached_property
    def status_since_from(self):
        return self._date("status_since_from")

    @cached_property
    def status_since_to(self):
        return self._date("status_since_to")

    @property
    def sort_options(self):
        if self.public:
            return {key: SORT_OPTIONS[key] for key in PUBLIC_SORT_OPTIONS}
        return SORT_OPTIONS

    @cached_property
    def sort(self):
        sort = self.params.get("sort", "")
        return sort if sort in self.sort_options else ""

    @cached_property
    def location_tree(self):
        return get_location_tree()

    @cached_property
    def status_types(self):
        return list(StatusType.objects.all())

    @cached_property
    def status_tree(self):
        return get_status_tree(self.status_types)

    @cached_property
    def selected_statuses(self):
        """The chosen statuses, where a group stands for all statuses in it."""
        statuses = set(self.statuses)
        for item in self.status_tree:
            if item.slug in statuses or statuses.issuperset(item.slugs):
                statuses.update([item.slug, *item.slugs])
        return statuses

    @property
    def archived_statuses(self):
        return [status.slug for status in self.status_types if status.is_archived]

    @cached_property
    def _properties(self):
        properties = AssetProperty.objects.order_by("order", "name")
        return [prop for prop in properties if prop.slug not in RESERVED_PARAMETERS]

    @cached_property
    def properties(self):
        """The properties to filter on, with the values that were chosen."""
        for prop in self._properties:
            prop.current_values = self._values(prop.slug)
            prop.current_min = parse_decimal(self.params.get(f"{prop.slug}_min"))
            prop.current_max = parse_decimal(self.params.get(f"{prop.slug}_max"))
        return self._properties

    def _property_conditions(self):
        for prop in self.properties:
            values = AssetPropertyValue.objects.filter(
                asset=OuterRef("pk"), property=prop
            )
            if prop.property_type == AssetPropertyType.NUMBER:
                if prop.current_min is None and prop.current_max is None:
                    continue
                values = values.annotate(
                    number=Case(
                        When(
                            value__regex=NUMBER_REGEX,
                            then=Cast(
                                "value",
                                DecimalField(max_digits=14, decimal_places=2),
                            ),
                        ),
                        default=None,
                    )
                )
                if prop.current_min is not None:
                    values = values.filter(number__gte=prop.current_min)
                if prop.current_max is not None:
                    values = values.filter(number__lte=prop.current_max)
            elif not prop.current_values:
                continue
            elif prop.property_type == AssetPropertyType.DROPDOWN:
                values = values.filter(value__in=prop.current_values)
            else:
                values = values.filter(value__icontains=prop.current_values[0])
            yield Exists(values)

    def _status_condition(self):
        if self.statuses:
            return Q(effective_status__in=self.selected_statuses)
        if self.public:
            return Q(effective_status=AssetStates.AVAILABLE)
        if self.query or self.holder:
            return Q()
        condition = ~Q(effective_status__in=self.archived_statuses)
        if "status_mismatch" in self.warnings:
            condition |= warning_condition("status_mismatch")
        return condition

    def _conditions(self):
        """Yield all active conditions, with the name of the facet they belong to."""
        if self.categories:
            yield "category", Q(category__in=self.categories)
        if self.sizes:
            yield "size", Q(size__in=self.sizes)
        if self.collections:
            yield "collection", Q(collection__in=self.collections)
        if self.locations:
            ids = set()
            for location in self.location_tree:
                if location.pk in self.locations:
                    ids |= location.descendant_ids
            yield "location", Q(location__in=ids)
        yield "status", self._status_condition()
        if self.min_value is not None:
            yield "price", Q(listing_price__gte=self.min_value)
        if self.max_value is not None:
            yield "price", Q(listing_price__lte=self.max_value)
        if self.warnings:
            condition = Q()
            for warning in self.warnings:
                condition |= Q(warning_condition(warning))
            yield "warning", condition
        if self.holder:
            yield "holder", Q(holder_id=self.holder.pk)
        if self.status_since_from:
            yield "since", Q(status_since__gte=self.status_since_from)
        if self.status_since_to:
            yield "since", Q(status_since__lte=self.status_since_to)
        if self.min_months:
            limit = date.today() - relativedelta(months=self.min_months)
            yield "age", Q(start_date__lte=limit)
        for condition in self._property_conditions():
            yield "property", condition

    def filter(self, without=None):
        """Return the matching assets, optionally ignoring the filters of one facet."""
        assets = with_holder(Asset.objects.all())
        if self.query:
            assets = assets.filter(pk__in=self.search_results)
        for facet, condition in self._conditions():
            if facet != without:
                assets = assets.filter(condition)
        return assets

    def _ordering(self):
        descending = self.sort.startswith("-")
        field = self.sort.removeprefix("-")
        if field == "name":
            order = [Upper(Substr("name", 1, 1)), Length("name"), F("name")]
        elif field == "price":
            order = [F("listing_price")]
        elif field == "start_date":
            order = [F("start_date")]
        elif field == "status_since":
            order = [F("status_since")]
        elif field == "location" and self.location_tree:
            order = [
                Case(
                    *[
                        When(location=location.pk, then=Value(position))
                        for position, location in enumerate(self.location_tree)
                    ],
                    default=None,
                    output_field=IntegerField(),
                ),
                F("location_nr"),
            ]
        elif field == "status":
            order = [
                Subquery(
                    StatusType.objects.filter(slug=OuterRef("effective_status")).values(
                        "order"
                    )[:1]
                )
            ]
        elif field == "created":
            order = [F("created_at")]
        elif self.query:
            return order_by_best_match(self.query, self.archived_statuses, self.public)
        else:
            return ["-created_at", "name"]
        return [
            (
                expression.desc(nulls_last=True)
                if descending
                else expression.asc(nulls_last=True)
            )
            for expression in order
        ] + ["name"]

    def assets(self):
        return self.filter().order_by(*self._ordering())

    def pks(self):
        return list(self.assets().values_list("pk", flat=True))

    def count(self, facet, field):
        """How many assets there are for every value, ignoring the filters of a facet."""
        matching = self.filter(without=facet).order_by().values("pk")
        assets = with_current_status(Asset.objects.filter(pk__in=matching))
        return dict(
            assets.order_by()
            .values(field)
            .annotate(asset_count=Count("pk"))
            .values_list(field, "asset_count")
        )

    @cached_property
    def price_range(self):
        return self.filter(without="price").aggregate(
            min=Min("listing_price"), max=Max("listing_price")
        )

    @cached_property
    def facets(self):
        return get_facets(self)

    @cached_property
    def chips(self):
        return get_chips(self)
