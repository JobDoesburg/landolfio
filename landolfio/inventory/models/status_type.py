from django.db import models
from django.utils.functional import cached_property
from django.utils.text import capfirst
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from inventory.models.asset import ISSUED_STATES, REPAIR_STATES, AssetStates

GROUP_LABELS = {
    "maintenance": _("maintenance"),
    "issued": _("issued"),
    "archived": _("archived"),
}
GROUP_BY_STATUS = {
    **dict.fromkeys(REPAIR_STATES, "maintenance"),
    **dict.fromkeys(ISSUED_STATES, "issued"),
}


def get_status_labels():
    """The name of every status, as it is set in the status types."""
    labels = dict(AssetStates.choices)
    labels.update((status.slug, status.label) for status in StatusType.objects.all())
    return labels


class StatusGroup:
    """Statuses that belong together, like all the ways to be handed out."""

    def __init__(self, slug):
        self.slug = slug
        self.label = self.short_label = str(GROUP_LABELS[slug])
        self.children = []

    def add(self, status):
        """Add a status, that does not have to repeat the name of the group."""
        status.short_label = status.label.removeprefix(f"{self.label} ")
        self.children.append(status)

    @property
    def slugs(self):
        return [status.slug for status in self.children]

    @property
    def background_color(self):
        return self.children[0].background_color

    @property
    def is_archived(self):
        return self.children[0].is_archived


def get_status_tree(status_types=None):
    """
    Return the statuses in display order, with groups for those that belong together.

    A group stands in the place of its first status. Groups and statuses both have
    `children`, the `slugs` of the statuses in it and a `short_label`.
    """
    if status_types is None:
        status_types = StatusType.objects.all()
    tree = []
    groups = {}
    for status in status_types:
        slug = "archived" if status.is_archived else GROUP_BY_STATUS.get(status.slug)
        if slug is None:
            tree.append(status)
            continue
        if slug not in groups:
            groups[slug] = StatusGroup(slug)
            tree.append(groups[slug])
        groups[slug].add(status)
    return tree


def get_status_choices():
    """All statuses to choose from in a form, in the same groups."""

    def get_choices(statuses):
        return [
            (status.slug, capfirst(status.label))
            for status in statuses
            if status.slug in AssetStates.values
        ]

    choices = []
    for item in get_status_tree():
        if item.children:
            choices.append((capfirst(item.label), get_choices(item.children)))
        else:
            choices += get_choices([item])
    return choices


class StatusType(models.Model):
    """
    Defines available status types for assets.

    This replaces the hardcoded AssetStates choices with a flexible model.
    """

    slug = models.SlugField(
        max_length=40,
        primary_key=True,
        verbose_name=_("slug"),
        help_text=_(
            "Unique identifier used in code (e.g., 'available', 'issued_rent')"
        ),
    )

    name = models.CharField(
        max_length=100,
        verbose_name=_("name"),
        help_text=_("Display name for this status"),
    )

    background_color = models.CharField(
        max_length=7,
        verbose_name=_("background color"),
        default="#0d6efd",
        help_text=_("Hex color code for background (e.g., '#198754' for green)"),
    )

    text_color = models.CharField(
        max_length=7,
        verbose_name=_("text color"),
        default="#ffffff",
        help_text=_("Hex color code for text (e.g., '#ffffff' for white)"),
    )

    is_archived = models.BooleanField(
        default=False,
        verbose_name=_("is archived"),
        help_text=_(
            "Indicates if this status means the asset is archived/no longer active"
        ),
    )

    order = models.IntegerField(
        default=0,
        verbose_name=_("order"),
        help_text=_("Display order in lists and dropdowns"),
    )

    class Meta:
        ordering = ["order", "name"]
        verbose_name = _("status type")
        verbose_name_plural = _("status types")

    children = ()

    def __str__(self):
        return self.name

    @property
    def label(self):
        """The name of this status, translated for the default status types."""
        return gettext(self.name.lower())

    @cached_property
    def short_label(self):
        return self.label

    @property
    def slugs(self):
        return [self.slug]
