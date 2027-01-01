from uuid import UUID

from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.utils.dateparse import parse_date
from django.views.generic import ListView

from inventory.models.asset import Asset
from inventory_frontend.changes import (
    ACTIONS,
    KINDS,
    OTHER_KIND,
    ChangeFilter,
    describe_changes,
)
from inventory_frontend.views.lists import EndlessListMixin
from inventory_frontend.views.mixins import StaffViewMixin


def parse_day(value):
    try:
        return parse_date(value)
    except ValueError:
        return None


def parse_uuid(value):
    try:
        return UUID(value)
    except ValueError:
        return None


class ChangeListView(
    EndlessListMixin, StaffViewMixin, PermissionRequiredMixin, ListView
):
    """Everything that was added, changed and removed, and by whom."""

    permission_required = "auditlog.view_logentry"
    context_object_name = "changes"

    def get_template_names(self):
        if self.list_part:
            return ["partials/change_items.html"]
        return ["changes.html"]

    def get_queryset(self):
        params = self.request.GET
        kinds = {**KINDS, "other": OTHER_KIND}
        user = params.get("user", "")
        self.users = get_user_model().objects.order_by("username")
        self.filter = ChangeFilter(
            query=params.get("q", "").strip(),
            kind=params.get("kind") if params.get("kind") in kinds else "",
            action=params.get("action") if params.get("action") in ACTIONS else "",
            user=self.users.filter(pk=user).first() if user.isdecimal() else None,
            until=parse_day(params.get("until", "")),
            asset=parse_uuid(params.get("asset", "")),
        )
        self.kinds = kinds
        return self.filter.get_changes()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        older_start = self.object_list.queryset_count
        page = context["page_obj"]
        context["changes"] = describe_changes(context["changes"])
        context["explain_older"] = (
            page.start_index() - 1 <= older_start < page.end_index()
        )
        if self.list_part:
            return context
        context["filter"] = self.filter
        context["kinds"] = [{**kind, "name": name} for name, kind in self.kinds.items()]
        context["actions"] = [
            {**action, "name": name} for name, action in ACTIONS.items()
        ]
        context["users"] = self.users
        context["is_filtered"] = any(vars(self.filter).values())
        if self.filter.asset:
            context["asset"] = Asset.objects.filter(pk=self.filter.asset).first()
        return context
