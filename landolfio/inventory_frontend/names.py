from django.utils.translation import ngettext

MAX_NAMES = 10


def join_names(names):
    """Join names for in a message, without making it endless for a large selection."""
    more = len(names) - MAX_NAMES
    if more <= 0:
        return ", ".join(names)
    return ngettext(
        "%(names)s and %(count)s other", "%(names)s and %(count)s others", more
    ) % {"names": ", ".join(names[:MAX_NAMES]), "count": more}
