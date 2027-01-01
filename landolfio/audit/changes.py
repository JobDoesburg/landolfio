from auditlog.models import LogEntry
from django.utils.text import capfirst
from django.utils.translation import gettext

EMPTY_VALUES = ("", "None")


def get_changes(entry, skip=()):
    """The name, old value and new value of what was changed, except in some fields."""
    model = entry.content_type.model_class()
    changes = {k: v for k, v in (entry.changes or {}).items() if k not in skip}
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
