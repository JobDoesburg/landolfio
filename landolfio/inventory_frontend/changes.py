"""What was added, changed and removed: the change log, and before that the history."""

from datetime import datetime, time, timedelta
from itertools import groupby

from auditlog.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.db.models.functions import TruncDate
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from audit.changes import get_changes
from inventory.models.asset import Asset
from inventory.models.remarks import Remark
from inventory.models.status_change import StatusChange
from inventory_frontend.queries import with_current_status
from tickets.models import Ticket

Action = LogEntry.Action

KINDS = {
    "assets": {
        "label": gettext_lazy("Instruments"),
        "icon": "fa-guitar",
        "models": {
            "asset",
            "assetperiod",
            "assetpropertyvalue",
            "attachment",
            "remark",
            "scantag",
            "statuschange",
        },
    },
    "tickets": {
        "label": gettext_lazy("Tickets"),
        "icon": "fa-ticket",
        "models": {"ticket", "newcustomer", "newrentalcustomer"},
    },
    "contacts": {
        "label": gettext_lazy("Customers"),
        "icon": "fa-user",
        "models": {"contact"},
    },
    "orders": {
        "label": gettext_lazy("Purchases and sales"),
        "icon": "fa-cart-shopping",
        "models": {
            "purchase",
            "purchasedocument",
            "purchaseitem",
            "sale",
            "saleitem",
        },
    },
}
OTHER_KIND = {"label": gettext_lazy("Other"), "icon": "fa-gear"}

ACTIONS = {
    "added": {"label": gettext_lazy("Added"), "action": Action.CREATE},
    "changed": {"label": gettext_lazy("Changed"), "action": Action.UPDATE},
    "removed": {"label": gettext_lazy("Removed"), "action": Action.DELETE},
}
ACTION_NAMES = {item["action"]: name for name, item in ACTIONS.items()}

DETAIL_PAGES = {
    "ticket": "ticket_detail",
    "newcustomer": "ticket_detail",
    "newrentalcustomer": "ticket_detail",
    "purchase": "purchase_detail",
    "sale": "sale_detail",
}

INITIAL_STATUS = "Initial status"


def get_kind(model):
    for kind in KINDS.values():
        if model in kind["models"]:
            return kind
    return OTHER_KIND


def get_source(entry):
    """How something was changed, if that was not just by somebody on the website."""
    path = (entry.additional_data or {}).get("path")
    if not path:
        return _("automatically")
    if path.startswith(reverse("mcp")):
        return _("through Claude")
    if path.startswith(reverse("assistant:conversation")):
        return _("through the assistant")
    if path.startswith("/moneybird/"):
        return _("through Moneybird")
    return "" if entry.actor_id or entry.actor_email else _("by a customer")


def get_start_of_day(day):
    return timezone.make_aware(datetime.combine(day, time.min))


class Sequence:
    """The newest items of a queryset, followed by older items from a list."""

    def __init__(self, queryset, older):
        self.queryset = queryset
        self.older = older

    @cached_property
    def queryset_count(self):
        return self.queryset.count()

    def __len__(self):
        return self.queryset_count + len(self.older)

    def __getitem__(self, part):
        count = self.queryset_count
        newest = list(self.queryset[part]) if part.start < count else []
        return (
            newest + self.older[max(part.start - count, 0) : max(part.stop - count, 0)]
        )


class ChangeFilter:
    """The changes that somebody is looking for, newest first."""

    def __init__(self, query="", kind="", action="", user=None, until=None, asset=None):
        self.query = query
        self.kind = kind
        self.action = action
        self.user = user
        self.until = until
        self.asset = asset

    def get_changes(self):
        return Sequence(self.get_entries(), self.get_older())

    def get_entries(self):
        entries = LogEntry.objects.select_related("content_type", "actor")
        known = set().union(*(kind["models"] for kind in KINDS.values()))
        if self.kind == "other":
            entries = entries.exclude(content_type__model__in=known)
        elif self.kind:
            entries = entries.filter(content_type__model__in=KINDS[self.kind]["models"])
        if self.action:
            entries = entries.filter(action=ACTIONS[self.action]["action"])
        if self.user:
            entries = entries.filter(actor=self.user)
        if self.until:
            entries = entries.filter(
                timestamp__lt=get_start_of_day(self.until + timedelta(days=1))
            )
        if self.asset:
            entries = entries.filter(
                Q(
                    content_type=ContentType.objects.get_for_model(Asset),
                    object_pk=str(self.asset),
                )
                | Q(additional_data__asset=str(self.asset))
            )
        for word in self.query.split():
            entries = entries.filter(
                Q(object_repr__icontains=word) | Q(changes__icontains=word)
            )
        return entries.order_by("-timestamp", "-pk")

    def get_older(self):
        """
        What was added before there was a log, as the day, asset, model and id.

        Statuses and remarks are at the day on which they happened, because many of them
        were entered all at once when the history was imported.
        """
        first = LogEntry.objects.order_by("timestamp").first()
        start = first.timestamp if first else timezone.now()
        start_day = timezone.localdate(start)
        if self.action not in ("", "added"):
            return []
        items = []
        if self.kind in ("", "assets") and not self.user:
            items += self.get_older_of_assets(start, start_day)
        if self.kind in ("", "tickets"):
            items += self.get_older_tickets(start)
        if self.until:
            items = [item for item in items if item[0] <= self.until]
        items.sort(key=lambda item: (item[0], item[1], item[3]), reverse=True)
        return items

    def search(self, queryset, *fields):
        for word in self.query.split():
            condition = Q()
            for field in fields:
                condition |= Q(**{f"{field}__icontains": word})
            queryset = queryset.filter(condition).distinct()
        return queryset

    def get_older_of_assets(self, start, start_day):
        assets = self.search(Asset.objects.filter(created_at__lt=start), "name")
        statuses = self.search(
            StatusChange.objects.filter(created_at__lt=start).exclude(
                comments=INITIAL_STATUS
            ),
            "asset__name",
            "comments",
            "contact__first_name",
            "contact__last_name",
            "contact__company_name",
        )
        logged = LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(Remark),
            action=Action.CREATE,
        ).values_list("object_id", flat=True)
        remarks = self.search(
            Remark.objects.filter(date__lte=start_day), "asset__name", "remark"
        )
        if self.asset:
            assets = assets.filter(pk=self.asset)
            statuses = statuses.filter(asset=self.asset)
            remarks = remarks.filter(asset=self.asset)
        logged = set(logged)
        return [
            *(
                (day, str(pk), "asset", 0)
                for pk, day in assets.order_by().values_list(
                    "pk", TruncDate("created_at")
                )
            ),
            *(
                (min(day, created_on), str(asset), "statuschange", pk)
                for pk, asset, day, created_on in statuses.order_by().values_list(
                    "pk", "asset", "status_date", TruncDate("created_at")
                )
            ),
            *(
                (day, str(asset), "remark", pk)
                for pk, asset, day in remarks.order_by().values_list(
                    "pk", "asset", "date"
                )
                if pk not in logged
            ),
        ]

    def get_older_tickets(self, start):
        tickets = self.search(
            Ticket.objects.filter(date_created__lt=start),
            "description",
            "ticket_type__name",
            "assets__name",
            "contact__first_name",
            "contact__last_name",
            "contact__company_name",
        )
        if self.user:
            tickets = tickets.filter(created_by=self.user)
        if self.asset:
            tickets = tickets.filter(assets=self.asset)
        return [
            (day, "", "ticket", pk)
            for pk, day in tickets.order_by().values_list(
                "pk", TruncDate("date_created")
            )
        ]


def get_entry_key(entry):
    """Changes with the same key are shown together."""
    asset = (entry.additional_data or {}).get("asset")
    if entry.content_type.model == "asset":
        asset = entry.object_pk
    subject = asset or (entry.content_type_id, entry.object_pk)
    return subject, entry.cid or timezone.localtime(entry.timestamp).replace(
        second=0, microsecond=0
    )


def describe_entry(entry):
    model = entry.content_type.model_class()
    name = model._meta.verbose_name if model else entry.content_type.model
    return {
        "action": ACTION_NAMES.get(entry.action, "changed"),
        "name": capfirst(str(name)),
        "changes": [
            {"name": label, "old": old, "new": new}
            for label, old, new in get_changes(entry, skip=("asset",))
        ],
    }


def describe_entries(entries):
    """One group of changes that were made at once to the same thing."""
    first = entries[0]
    subject, _request = get_entry_key(first)
    model = first.content_type.model
    page = DETAIL_PAGES.get(model)
    is_deleted = any(
        entry.action == Action.DELETE and entry.object_pk == first.object_pk
        for entry in entries
    )
    return {
        "id": f"change-{first.pk}",
        "asset_pk": subject if isinstance(subject, str) else None,
        "title": first.object_repr,
        "url": (
            reverse(f"inventory_frontend:{page}", args=[first.object_pk])
            if page and not is_deleted
            else ""
        ),
        "icon": get_kind(model)["icon"],
        "at": first.timestamp,
        "who": (first.actor and (first.actor.get_full_name() or str(first.actor)))
        or first.actor_email,
        "source": get_source(first),
        "lines": [describe_entry(entry) for entry in entries],
    }


def describe_older(items):
    """Describe the older items of one page, grouped by day and asset."""
    remarks = Remark.objects.in_bulk([item[3] for item in items if item[2] == "remark"])
    statuses = StatusChange.objects.select_related("contact").in_bulk(
        [item[3] for item in items if item[2] == "statuschange"]
    )
    tickets = Ticket.objects.select_related(
        "ticket_type", "contact", "created_by"
    ).in_bulk([item[3] for item in items if item[2] == "ticket"])

    def describe(model, pk):
        if model == "statuschange":
            change = statuses[pk]
            values = [
                (_("New status"), change.get_new_status_display()),
                (_("Customer"), change.contact),
                (_("Comments"), change.comments),
            ]
            name = StatusChange._meta.verbose_name
        elif model == "remark":
            values = [(_("Remark"), remarks[pk].remark)]
            name = Remark._meta.verbose_name
        elif model == "ticket":
            ticket = tickets[pk]
            values = [
                (_("Customer"), ticket.contact),
                (_("Description"), ticket.description),
            ]
            name = Ticket._meta.verbose_name
        else:
            values = []
            name = Asset._meta.verbose_name
        return {
            "action": "added",
            "name": capfirst(str(name)),
            "changes": [
                {"name": label, "old": "", "new": str(value)}
                for label, value in values
                if value
            ],
        }

    groups = []
    for (day, asset_pk, ticket_pk), group in groupby(
        items, key=lambda item: (item[0], item[1], "" if item[1] else item[3])
    ):
        group = list(group)
        ticket = tickets[ticket_pk] if ticket_pk else None
        creator = ticket and ticket.created_by
        _day, _pk, model, pk = group[0]
        groups.append(
            {
                "id": f"{model}-{pk or asset_pk}",
                "asset_pk": asset_pk or None,
                "title": str(ticket or ""),
                "url": ticket.get_absolute_url() if ticket else "",
                "icon": KINDS["tickets" if ticket else "assets"]["icon"],
                "day": day,
                "who": creator and (creator.get_full_name() or str(creator)),
                "lines": [describe(model, pk) for _day, _pk, model, pk in group],
            }
        )
    return groups


def add_assets(groups):
    """Add the assets to the groups, or the last name of those that are deleted."""
    pks = {group["asset_pk"] for group in groups if group["asset_pk"]}
    assets = {
        str(asset.pk): asset
        for asset in with_current_status(Asset.objects.filter(pk__in=pks))
        .select_related("category", "collection", "size")
        .prefetch_related("attachments")
        .defer("moneybird_data", "raw_data")
    }
    names = dict(
        LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(Asset),
            object_pk__in=pks - assets.keys(),
        )
        .order_by("timestamp")
        .values_list("object_pk", "object_repr")
    )
    for group in groups:
        pk = group["asset_pk"]
        group["asset"] = assets.get(pk)
        if pk and not group["asset"]:
            group["title"] = names.get(pk, group["title"])


def describe_changes(items):
    """Describe the changes of one page, with those that belong together in a group."""
    entries = [item for item in items if isinstance(item, LogEntry)]
    older = items[len(entries) :]
    groups = [
        describe_entries(list(group)) for _key, group in groupby(entries, get_entry_key)
    ]
    older_groups = describe_older(older)
    if older_groups:
        older_groups[0]["is_first_older"] = True
    groups += older_groups
    add_assets(groups)
    return groups
