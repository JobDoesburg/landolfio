import json
from datetime import date

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import ListView

from accounting.models.contact import Contact
from inventory.models.asset_property import AssetProperty, AssetPropertyValue
from inventory_frontend.context_processors import (
    CUSTOMER_MODE_COOKIE,
    is_customer_mode,
)
from inventory_frontend.filters import SORT_OPTIONS, WARNINGS, AssetFilter
from inventory_frontend.models import SavedView
from inventory_frontend.search import explain_matches
from inventory_frontend.status_actions import get_bulk_action
from inventory_frontend.templatetags.inventory_tags import (
    get_ownership_label,
    get_status_types,
)
from inventory_frontend.views.mixins import StaffViewMixin

PAGE_SIZE = 60
LIST_PARTS = ("list-previous", "list-next")
LIST_VIEWS = ("grid", "table")
PREFERENCES_KEY = "list_preferences"
CLEAR_SELECTION_KEY = "clear_selection"

CUSTOMER_PARAMETERS = (
    "q",
    "category",
    "size",
    "min_value",
    "max_value",
    "sort",
    "page",
)


def get_preferences(request):
    stored = request.session.get(PREFERENCES_KEY, {})
    return {
        "view": stored.get("view", LIST_VIEWS[0]),
        "columns": stored.get("columns", []),
    }


def get_asset_filter(request, params=None):
    """The filter for a list URL, limited to what customers may see and use."""
    params = request.GET if params is None else params
    if not is_customer_mode(request):
        return AssetFilter(params)
    allowed = QueryDict(mutable=True)
    for name in CUSTOMER_PARAMETERS:
        if name in params:
            allowed.setlist(name, params.getlist(name))
    return AssetFilter(allowed, public=True)


def get_list_url(querystring=""):
    url = reverse("inventory_frontend:list")
    return f"{url}?{querystring}" if querystring else url


def redirect_back(request, fallback=None):
    """Redirect to the page in the `next` parameter, if that is a page of this site."""
    url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        url = fallback or get_list_url()
    return redirect(url)


class EndlessListMixin:
    """A list to which more items are added while scrolling."""

    paginate_by = PAGE_SIZE

    @property
    def list_part(self):
        """The end of the list to which more items are added while scrolling."""
        if self.request.htmx and self.request.htmx.target in LIST_PARTS:
            return self.request.htmx.target
        return None

    def paginate_queryset(self, queryset, page_size):
        """Show the last page instead of an error if there are fewer pages by now."""
        paginator = self.get_paginator(queryset, page_size)
        page = paginator.get_page(self.request.GET.get(self.page_kwarg))
        return paginator, page, page.object_list, page.has_other_pages()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context[self.context_object_name] = list(context["object_list"])
        params = self.request.GET.copy()
        params.pop("page", None)
        context["list_query"] = params.urlencode()
        page = context["page_obj"]
        context["show_previous"] = self.list_part != "list-next" and page.has_previous()
        context["show_next"] = self.list_part != "list-previous" and page.has_next()
        return context

    def render_to_response(self, context, **response_kwargs):
        response = super().render_to_response(context, **response_kwargs)
        patch_vary_headers(
            response, ["HX-Request", "HX-History-Restore-Request", "HX-Target"]
        )
        return response


class AssetListView(EndlessListMixin, LoginRequiredMixin, ListView):
    context_object_name = "assets"

    def get_template_names(self):
        if self.list_part:
            return ["partials/list_items.html"]
        if is_customer_mode(self.request):
            return ["customer_list.html"]
        if self.request.htmx and not self.request.htmx.history_restore_request:
            return ["partials/list_update.html"]
        return ["list.html"]

    def get_queryset(self):
        self.asset_filter = get_asset_filter(self.request)
        return (
            self.asset_filter.assets()
            .select_related("category", "collection", "size")
            .prefetch_related("attachments", "property_values__property")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        asset_filter = self.asset_filter
        assets = context["assets"]

        locations = {location.pk: location for location in asset_filter.location_tree}
        status_types = get_status_types(self.request)
        contacts = Contact.objects.in_bulk(
            {asset.latest_contact_id for asset in assets if asset.latest_contact_id}
        )
        for asset in assets:
            if asset.location_id:
                asset.location = locations[asset.location_id]
            asset._status_types_by_slug = status_types
            asset.holder = contacts.get(asset.latest_contact_id)

        preferences = get_preferences(self.request)

        context["filter"] = asset_filter
        context["preferences"] = preferences
        context["sort_options"] = SORT_OPTIONS
        context["warning_options"] = WARNINGS
        context["visible_properties"] = [
            prop
            for prop in asset_filter.properties
            if prop.slug in preferences["columns"]
        ]
        context["saved_views"] = SavedView.objects.all()
        context["as_table"] = preferences["view"] == "table" and not is_customer_mode(
            self.request
        )
        if self.get_template_names() == ["list.html"]:
            context["bulk_action"] = get_bulk_action()
            context["locations"] = asset_filter.location_tree
            context["today"] = date.today()
        context["clear_selection"] = self.request.session.pop(
            CLEAR_SELECTION_KEY, False
        )
        return context


class ListPreferencesView(LoginRequiredMixin, View):
    """Remember how the user wants to see the list."""

    def post(self, request):
        preferences = get_preferences(request)
        if request.POST.get("view") in LIST_VIEWS:
            preferences["view"] = request.POST["view"]
        if "columns_submitted" in request.POST:
            preferences["columns"] = list(
                AssetProperty.objects.filter(
                    slug__in=request.POST.getlist("columns")
                ).values_list("slug", flat=True)
            )
        request.session[PREFERENCES_KEY] = preferences
        return redirect_back(request)


class ListSelectionView(StaffViewMixin, View):
    """The ids and names of all assets in a list, to select them all at once."""

    def get(self, request):
        assets = get_asset_filter(request).assets().values_list("pk", "name")
        return JsonResponse({str(pk): name for pk, name in assets})


class SavedViewCreateView(StaffViewMixin, View):
    def post(self, request):
        name = request.POST.get("name", "").strip()[:100]
        params = QueryDict(request.POST.get("querystring", ""), mutable=True)
        params.pop("page", None)
        querystring = params.urlencode()
        if not name:
            messages.error(request, _("Give the view a name."))
            return redirect(get_list_url(querystring))
        _view, created = SavedView.objects.update_or_create(
            name=name,
            defaults={"querystring": querystring},
            create_defaults={"querystring": querystring, "created_by": request.user},
        )
        if created:
            messages.success(request, _("View “%(name)s” saved.") % {"name": name})
        else:
            messages.success(request, _("View “%(name)s” updated.") % {"name": name})
        return redirect(get_list_url(querystring))


class SavedViewDeleteView(StaffViewMixin, View):
    def post(self, request, pk):
        saved_view = get_object_or_404(SavedView, pk=pk)
        saved_view.delete()
        messages.success(
            request, _("View “%(name)s” deleted.") % {"name": saved_view.name}
        )
        return redirect_back(request)


class CustomerModeView(LoginRequiredMixin, View):
    """Switch between the internal pages and the pages to show to customers."""

    def post(self, request):
        enable = not is_customer_mode(request)
        response = redirect_back(request)
        if enable:
            response.set_cookie(
                CUSTOMER_MODE_COOKIE,
                "true",
                max_age=365 * 24 * 60 * 60,
                secure=request.is_secure(),
                httponly=True,
                samesite="Lax",
            )
        else:
            response.delete_cookie(CUSTOMER_MODE_COOKIE)
        return response


class AssetAutocompleteView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        query = request.GET.get("q", "").strip()
        if len(query) < 2:
            return JsonResponse([], safe=False)

        params = QueryDict(mutable=True)
        params["q"] = query
        matches = get_asset_filter(request, params).assets()
        assets = matches.select_related(
            "category", "collection", "size"
        ).prefetch_related("attachments")
        assets = list(assets[:8])
        reasons = {} if is_customer_mode(request) else explain_matches(assets, query)
        status_types = get_status_types(request)
        suggestions = []
        for asset in assets:
            status = status_types.get(asset.current_status)
            photo = next(iter(asset.photos), None)
            suggestions.append(
                {
                    "id": str(asset.pk),
                    "name": asset.name,
                    "description": " · ".join(
                        str(part)
                        for part in (
                            asset.category and asset.category.name_singular,
                            asset.size,
                        )
                        if part
                    ),
                    "status": (
                        status.label if status else str(asset.current_status_display)
                    ),
                    "color": status.background_color if status else "#adb5bd",
                    "ownership": (
                        None
                        if is_customer_mode(request)
                        else get_ownership_label(asset.collection)
                    ),
                    "photo": photo.thumbnail_url if photo else None,
                    "price": (
                        None
                        if asset.listing_price is None or is_customer_mode(request)
                        else str(asset.listing_price)
                    ),
                    "match": reasons.get(asset.pk),
                    "url": reverse("inventory_frontend:detail", args=[asset.pk]),
                }
            )
        return JsonResponse(
            suggestions, safe=False, headers={"X-Total-Count": matches.count()}
        )


class PropertyValueAutocompleteView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        query = request.GET.get("q", "").strip()
        prop = AssetProperty.objects.filter(
            slug=request.GET.get("property_id", "").strip()
        ).first()
        if not query or prop is None:
            return JsonResponse([], safe=False)

        values = (
            AssetPropertyValue.objects.filter(property=prop, value__icontains=query)
            .exclude(value="")
            .order_by("value")
            .values_list("value", flat=True)
            .distinct()[:10]
        )
        return JsonResponse([{"name": value} for value in values], safe=False)


class ContactAutocompleteView(StaffViewMixin, View):
    def get(self, request, *args, **kwargs):
        query = request.GET.get("q", "").strip()
        if len(query) < 2:
            return JsonResponse([], safe=False)

        contacts = Contact.objects.all()
        for word in query.split():
            contacts = (
                contacts.filter(company_name__icontains=word)
                | contacts.filter(first_name__icontains=word)
                | contacts.filter(last_name__icontains=word)
            )
        return JsonResponse(
            [
                {
                    "id": contact.pk,
                    "name": str(contact),
                    "description": contact.city or "",
                }
                for contact in contacts[:10]
            ],
            safe=False,
        )


def parse_asset_ids(request):
    """Read the selected asset ids from a submitted form."""
    try:
        ids = json.loads(request.POST.get("asset_ids", "[]"))
    except json.JSONDecodeError:
        return []
    return ids if isinstance(ids, list) else []
