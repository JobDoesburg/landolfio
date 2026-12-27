from django.contrib import messages
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.generic import FormView, TemplateView

from inventory.models.asset import STATES_WITH_LOCATION, Asset
from inventory.models.collection import Collection
from inventory.models.location import get_location_tree
from inventory.numbers import get_next_registration_number
from inventory_frontend.forms import RegistrationForm
from inventory_frontend.queries import with_current_status
from inventory_frontend.status_actions import ARCHIVED_STATES
from inventory_frontend.views.mixins import StaffViewMixin
from inventory_frontend.views.orders import get_size_categories


class OthersView(StaffViewMixin, TemplateView):
    """The instruments of somebody else: what is here first, then the others."""

    template_name = "others.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        collections = list(Collection.objects.filter(is_ours=False))
        assets = (
            with_current_status(Asset.objects.defer("moneybird_data", "raw_data"))
            .filter(collection__in=collections)
            .select_related("category", "collection", "size")
            .prefetch_related("attachments")
            .order_by("-created_at")
        )
        locations = {location.pk: location for location in get_location_tree()}
        groups = {collection.pk: ([], []) for collection in collections}
        for asset in assets:
            if asset.location_id:
                asset.location = locations[asset.location_id]
            if asset.effective_status not in ARCHIVED_STATES:
                is_here = asset.effective_status in STATES_WITH_LOCATION
                groups[asset.collection_id][0 if is_here else 1].append(asset)
        context["groups"] = [
            {
                "collection": collection,
                "here": groups[collection.pk][0],
                "elsewhere": groups[collection.pk][1],
            }
            for collection in collections
        ]
        return context


class RegisterView(StaffViewMixin, FormView):
    """Register an instrument of somebody else, and take photos of it right away."""

    template_name = "register.html"
    form_class = RegistrationForm

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            next_number=get_next_registration_number(),
            size_categories=get_size_categories(),
            **kwargs,
        )

    def form_valid(self, form):
        asset = form.save()
        asset.create_status_change(
            new_status=form.status,
            status_date=timezone.localdate(),
            comments=_("Registered"),
        )
        messages.success(self.request, _("%(name)s is created.") % {"name": asset.name})
        if "take_photos" in self.request.POST:
            return redirect("inventory_frontend:photo_session", asset.pk)
        return redirect(asset)
