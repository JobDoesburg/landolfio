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
from django.db.models.functions import Cast, Coalesce, Length, Substr, Upper
from django.utils.dateparse import parse_date
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounting.models.contact import Contact
from inventory.models.asset import (
    ISSUED_STATES,
    STATES_WITH_LOCATION,
    Asset,
    AssetStates,
)
from inventory.models.asset_property import (
    AssetProperty,
    AssetPropertyType,
    AssetPropertyValue,
)
from inventory.models.attachment import IMAGE_EXTENSIONS, Attachment
from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.location import get_location_tree
from inventory.models.remarks import Remark
from inventory.models.status_change import StatusChange
from inventory.models.status_type import StatusType
from tickets.models import Ticket

WARNINGS = {
    "status_mismatch": gettext_lazy("Status mismatch"),
    "non_commerce_linked": gettext_lazy("Non-commerce in Moneybird"),
    "missing_sources": gettext_lazy("Missing sources"),
    "no_photos": gettext_lazy("No photos"),
    "new_photos": gettext_lazy("New photos needed"),
    "no_price": gettext_lazy("No price"),
    "no_location": gettext_lazy("No location"),
}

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

NUMBER_REGEX = r"^-?[0-9]{1,11}(\.[0-9]+)?$"


def with_current_status(queryset):
    """Annotate assets with their current status, its date and its contact."""
    latest = StatusChange.objects.filter(
        asset=OuterRef("pk"), new_status__isnull=False
    ).order_by("-status_date", "-created_at")
    queryset = queryset.annotate(
        latest_status_from_changes=Subquery(latest.values("new_status")[:1]),
        status_since=Subquery(latest.values("status_date")[:1]),
        latest_contact_id=Subquery(latest.values("contact")[:1]),
    )
    return queryset.annotate(
        effective_status=Coalesce("latest_status_from_changes", "local_status")
    )


def get_families():
    """
    The categories, with the bows directly after the instruments they belong to.

    The name of an instrument is also the name of the family, such as cello for the
    categories cello and cellostok.
    """
    families = {}
    for category in Category.objects.all():
        family = category.name_singular.lower().removesuffix(BOW_SUFFIX)
        families.setdefault(family, []).append(category)
    for family, categories in families.items():
        categories.sort(key=lambda category: category.name_singular.lower() != family)
    return families


def count_by_category(assets):
    """
    The categories and sizes of these assets, with how many there are of each.

    Categories of the same family follow each other.
    """
    counts = {}
    for category, size, count in (
        assets.order_by()
        .values("category", "size")
        .annotate(asset_count=Count("pk"))
        .values_list("category", "size", "asset_count")
    ):
        counts.setdefault(category, {})[size] = count
    sizes = list(Size.objects.all())
    return [
        {
            "category": category,
            "family": family,
            "count": sum(counts[category.pk].values()),
            "sizes": [
                {"size": size, "count": counts[category.pk][size.pk]}
                for size in sizes
                if size.pk in counts[category.pk]
            ],
        }
        for family, categories in get_families().items()
        for category in categories
        if category.pk in counts
    ]


BOW_SUFFIX = "stok"

PUBLIC_SEARCH_FIELDS = (
    "name",
    "category__name",
    "category__name_singular",
    "size__name",
)

INTERNAL_SEARCH_FIELDS = ("location__name",)

CONTACT_SEARCH_FIELDS = (
    "contact__first_name",
    "contact__last_name",
    "contact__company_name",
)


def _contains(fields, word):
    condition = Q()
    for field in fields:
        condition |= Q(**{f"{field}__icontains": word})
    return condition


def search_assets(query, public=False):
    """Find assets for which every word of the query matches somewhere."""
    fields = PUBLIC_SEARCH_FIELDS
    related = [(AssetPropertyValue, "asset", ("value",))]
    if not public:
        fields += INTERNAL_SEARCH_FIELDS
        related += [
            (Remark, "asset", ("remark",)),
            (StatusChange, "asset", ("comments", *CONTACT_SEARCH_FIELDS)),
            (Ticket, "assets", ("description", *CONTACT_SEARCH_FIELDS)),
        ]
    assets = Asset.objects.all()
    for word in query.split():
        condition = _contains(fields, word)
        for model, asset_field, related_fields in related:
            matches = model.objects.filter(
                _contains(related_fields, word), **{f"{asset_field}__isnull": False}
            )
            condition |= Q(pk__in=matches.order_by().values(asset_field))
        assets = assets.filter(condition)
    return assets


def get_photos(**kwargs):
    """The attachments that are images, instead of for example a PDF."""
    condition = Q()
    for extension in IMAGE_EXTENSIONS:
        condition |= Q(attachment__iendswith=extension)
    return Attachment.objects.filter(condition, **kwargs)


def warning_condition(warning):
    """Return the condition for a warning, for assets with their current status."""
    if warning == "status_mismatch":
        sold_mismatch = Q(effective_status="sold") & (
            Q(disposal__isnull=True) | ~Q(disposal="divested")
        )
        amortized_mismatch = Q(effective_status="amortized") & (
            Q(disposal__isnull=True) | ~Q(disposal="out_of_use")
        )
        return Q(moneybird_asset_id__isnull=False) & (
            sold_mismatch
            | amortized_mismatch
            | (Q(disposal="divested") & ~Q(effective_status="sold"))
            | (Q(disposal="out_of_use") & ~Q(effective_status="amortized"))
        )
    if warning == "non_commerce_linked":
        return Q(
            collection__commerce=False,
            moneybird_asset_id__isnull=False,
            disposal__isnull=True,
        )
    if warning == "missing_sources":
        return Q(moneybird_asset_id__isnull=False) & (
            Q(moneybird_data__isnull=True)
            | ~Q(moneybird_data__has_key="sources")
            | Q(moneybird_data__sources=[])
            | Q(moneybird_data__sources=None)
        )
    if warning == "no_photos":
        return ~Q(pk__in=get_photos().values("asset"))
    if warning == "new_photos":
        return Q(new_photos_needed_since__isnull=False) & ~Exists(
            get_photos(
                asset=OuterRef("pk"), created_at__gt=OuterRef("new_photos_needed_since")
            )
        )
    if warning == "no_price":
        return Q(listing_price__isnull=True) | Q(listing_price=0)
    if warning == "no_location":
        return Q(location__isnull=True, effective_status__in=STATES_WITH_LOCATION)
    return Q()


def parse_decimal(value):
    try:
        number = Decimal((value or "").strip().replace(",", "."))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


class AssetFilter:
    """Filters, sorts and counts assets based on the parameters of a list URL."""

    def __init__(self, params, public=False):
        self.params = params
        self.public = public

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
        return self.params.get("q", "").strip()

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

    @cached_property
    def sort(self):
        sort = self.params.get("sort", "")
        return sort if sort in SORT_OPTIONS else ""

    @cached_property
    def location_tree(self):
        return get_location_tree()

    @cached_property
    def status_types(self):
        return list(StatusType.objects.all())

    @cached_property
    def properties(self):
        properties = []
        for prop in AssetProperty.objects.order_by("order", "name"):
            if prop.slug in RESERVED_PARAMETERS:
                continue
            prop.current_values = self._values(prop.slug)
            prop.current_min = parse_decimal(self.params.get(f"{prop.slug}_min"))
            prop.current_max = parse_decimal(self.params.get(f"{prop.slug}_max"))
            properties.append(prop)
        return properties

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
            return Q(effective_status__in=self.statuses)
        if self.public:
            return Q(effective_status=AssetStates.AVAILABLE)
        if self.query or self.holder:
            return Q()
        archived = [s.slug for s in self.status_types if s.is_archived]
        condition = ~Q(effective_status__in=archived)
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
            yield "holder", Q(
                latest_contact_id=self.holder.pk, effective_status__in=ISSUED_STATES
            )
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
        assets = with_current_status(Asset.objects.all())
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
            return [
                Case(
                    When(name__iexact=self.query, then=Value(0)),
                    When(name__istartswith=self.query, then=Value(1)),
                    When(name__icontains=self.query, then=Value(2)),
                    default=Value(3),
                    output_field=IntegerField(),
                ),
                "-created_at",
                "name",
            ]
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

    def _counts(self, facet, field):
        matching = self.filter(without=facet).order_by().values("pk")
        assets = with_current_status(Asset.objects.filter(pk__in=matching))
        return dict(
            assets.order_by()
            .values(field)
            .annotate(asset_count=Count("pk"))
            .values_list(field, "asset_count")
        )

    @cached_property
    def facets(self):
        """All filter options, with how many assets each of them would give."""
        options = []

        def simple(name, label, objects, selected):
            counts = self._counts(name, name)
            options.append(
                {
                    "name": name,
                    "label": label,
                    "selected": len(selected),
                    "options": [
                        {
                            "value": obj.pk,
                            "label": str(obj),
                            "count": counts.get(obj.pk, 0),
                            "checked": obj.pk in selected,
                        }
                        for obj in objects
                    ],
                }
            )

        families = get_families().values()
        simple(
            "category",
            _("Category"),
            [category for family in families for category in family],
            self.categories,
        )
        bows = {category.pk for family in families for category in family[1:]}
        for option in options[-1]["options"]:
            option["depth"] = int(option["value"] in bows)
        simple("size", _("Size"), Size.objects.all(), self.sizes)

        status_counts = self._counts("status", "effective_status")
        options.append(
            {
                "name": "status",
                "label": _("Status"),
                "selected": len(self.statuses),
                "options": [
                    {
                        "value": status.slug,
                        "label": status.label,
                        "count": status_counts.get(status.slug, 0),
                        "checked": status.slug in self.statuses,
                        "color": status.background_color,
                        "archived": status.is_archived,
                    }
                    for status in self.status_types
                ],
            }
        )

        location_counts = self._counts("location", "location")
        options.append(
            {
                "name": "location",
                "label": _("Location"),
                "selected": len(self.locations),
                "options": [
                    {
                        "value": location.pk,
                        "label": location.name,
                        "count": sum(
                            location_counts.get(pk, 0) for pk in location.descendant_ids
                        ),
                        "checked": location.pk in self.locations,
                        "depth": location.depth,
                    }
                    for location in self.location_tree
                ],
            }
        )

        simple(
            "collection", _("Collection"), Collection.objects.all(), self.collections
        )
        return options

    @cached_property
    def price_range(self):
        return self.filter(without="price").aggregate(
            min=Min("listing_price"), max=Max("listing_price")
        )

    @cached_property
    def chips(self):
        """The active filters, as labels that can be removed one by one."""
        chips = []

        def add(name, value, label):
            params = self.params.copy()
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

        if self.query:
            add("q", self.params.get("q"), f"“{self.query}”")
        for facet in self.facets:
            for option in facet["options"]:
                if option["checked"]:
                    add(facet["name"], option["value"], option["label"])
        for warning in self.warnings:
            add("warning", warning, str(WARNINGS[warning]))
        if self.min_value is not None:
            add(
                "min_value",
                self.params["min_value"],
                _("From €%(price)s") % {"price": self.min_value},
            )
        if self.max_value is not None:
            add(
                "max_value",
                self.params["max_value"],
                _("Up to €%(price)s") % {"price": self.max_value},
            )
        if self.holder:
            add("holder", self.params["holder"], str(self.holder))
        if self.status_since_from:
            add(
                "status_since_from",
                self.params["status_since_from"],
                _("Status since %(date)s or later")
                % {"date": date_format(self.status_since_from, "d-m-Y")},
            )
        if self.status_since_to:
            add(
                "status_since_to",
                self.params["status_since_to"],
                _("Status since %(date)s or earlier")
                % {"date": date_format(self.status_since_to, "d-m-Y")},
            )
        if self.min_months:
            add(
                "min_months",
                self.params["min_months"],
                _("Owned for %(months)s months or longer")
                % {"months": self.min_months},
            )
        for prop in self.properties:
            unit = f" {prop.unit}" if prop.unit else ""
            if prop.property_type == AssetPropertyType.NUMBER:
                if prop.current_min is not None:
                    name = f"{prop.slug}_min"
                    label = f"{prop.name} ≥ {prop.current_min}{unit}"
                    add(name, self.params[name], label)
                if prop.current_max is not None:
                    name = f"{prop.slug}_max"
                    label = f"{prop.name} ≤ {prop.current_max}{unit}"
                    add(name, self.params[name], label)
            else:
                for value in prop.current_values:
                    add(prop.slug, value, f"{prop.name}: {value}")
        return chips


def count_warnings():
    """Count how many assets have each of the warnings."""
    archived = StatusType.objects.filter(is_archived=True).values("slug")
    assets = with_current_status(Asset.objects.all())
    active = assets.exclude(effective_status__in=archived)
    counts = []
    for slug, label in WARNINGS.items():
        candidates = assets if slug == "status_mismatch" else active
        count = candidates.filter(warning_condition(slug)).count()
        if count:
            counts.append({"slug": slug, "label": label, "count": count})
    return counts
