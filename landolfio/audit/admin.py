from auditlog.models import LogEntry
from django.contrib import admin
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.text import capfirst
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from inventory.models.asset import Asset

EMPTY_VALUES = ("", "None")


def get_changes(entry):
    """The name, old value and new value of everything that was changed."""
    model = entry.content_type.model_class()
    changes = entry.changes or {}
    if model is None:
        return [(name, "", str(value)) for name, value in changes.items()]
    fields = {field.name for field in model._meta.get_fields()}
    values = {k: v for k, v in changes.items() if isinstance(v, list)}
    rows = [
        (name, *pair)
        for name, pair in LogEntry(
            content_type=entry.content_type, changes=values
        ).changes_display_dict.items()
    ]
    for name, change in changes.items():
        if name in values:
            continue
        label = model._meta.get_field(name).verbose_name if name in fields else name
        objects = ", ".join(change["objects"])
        is_added = change["operation"] == "add"
        rows.append((label, "" if is_added else objects, objects if is_added else ""))
    words = {"True": gettext("Yes"), "False": gettext("No")}
    return sorted(
        (
            capfirst(str(name)),
            "" if old in EMPTY_VALUES else words.get(old, old),
            "" if new in EMPTY_VALUES else words.get(new, new),
        )
        for name, old, new in rows
        if not (old in EMPTY_VALUES and new in EMPTY_VALUES)
    )


class LinkFilter(admin.SimpleListFilter):
    """A filter that is only turned on by a link, and turned off here."""

    def lookups(self, request, model_admin):
        return []

    def has_output(self):
        return bool(self.value())

    def get_display(self):
        return self.value()

    def choices(self, changelist):
        yield {
            "selected": False,
            "query_string": changelist.get_query_string(remove=[self.parameter_name]),
            "display": _("All"),
        }
        yield {
            "selected": True,
            "query_string": changelist.get_query_string(),
            "display": self.get_display(),
        }


class AssetFilter(LinkFilter):
    title = _("asset")
    parameter_name = "asset"

    def get_display(self):
        entry = self.get_entries().filter(object_pk=self.value()).first()
        return entry.object_repr if entry else self.value()

    @staticmethod
    def get_entries():
        content_type = ContentType.objects.get_for_model(Asset)
        return LogEntry.objects.filter(content_type=content_type)

    def queryset(self, request, queryset):
        """The changes of the asset itself, and of what belongs to it."""
        if not self.value():
            return queryset
        return queryset.filter(
            Q(pk__in=self.get_entries().filter(object_pk=self.value()).values("pk"))
            | Q(additional_data__asset=self.value())
        )


class RequestFilter(LinkFilter):
    title = _("changed at once")
    parameter_name = "cid"

    def queryset(self, request, queryset):
        return queryset.filter(cid=self.value()) if self.value() else queryset


admin.site.unregister(LogEntry)


@admin.register(LogEntry)
class LogEntryAdmin(admin.ModelAdmin):
    date_hierarchy = "timestamp"
    list_display = ["time", "who", "action", "what", "changes_table", "source"]
    list_display_links = None
    list_filter = [
        AssetFilter,
        RequestFilter,
        "action",
        ("actor", admin.RelatedOnlyFieldListFilter),
        ("content_type", admin.RelatedOnlyFieldListFilter),
    ]
    list_per_page = 50
    list_select_related = ["content_type", "actor"]
    search_fields = ["object_repr", "changes", "actor__username"]
    search_help_text = _("Search by number, name, or an old or new value")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description=_("time"), ordering="timestamp")
    def time(self, entry):
        return entry.timestamp

    @admin.display(description=_("who"), ordering="actor")
    def who(self, entry):
        return entry.actor or entry.actor_email

    @admin.display(description=_("what"))
    def what(self, entry):
        meta = entry.content_type
        text = format_html("{}<br>{}", capfirst(meta.name), entry.object_repr)
        if entry.action == LogEntry.Action.DELETE:
            return text
        try:
            url = reverse(
                f"admin:{meta.app_label}_{meta.model}_change", args=[entry.object_pk]
            )
        except NoReverseMatch:
            return text
        return format_html('<a href="{}">{}</a>', url, text)

    @admin.display(description=_("changes"))
    def changes_table(self, entry):
        return format_html_join(
            mark_safe("<br>"),
            "<strong>{}:</strong> {} → {}",
            ((name, old or "–", new or "–") for name, old, new in get_changes(entry)),
        )

    @admin.display(description=_("via"))
    def source(self, entry):
        path = (entry.additional_data or {}).get("path")
        if not path:
            return _("background task")
        return format_html(
            '<a href="?cid={}" title="{}">{}</a>',
            entry.cid,
            _("Show what was changed at once"),
            path,
        )
