from django.db.models import prefetch_related_objects
from django.views.generic import TemplateView

from inventory.models.asset import STATES_WITH_LOCATION, Asset
from inventory.models.category import Category, Size
from inventory.models.location import get_location_tree
from inventory.models.status_type import get_status_labels
from inventory.numbers import shorten_registration
from inventory_frontend.queries import count_by_category, with_current_status
from inventory_frontend.search import join_number
from inventory_frontend.views.mixins import StaffViewMixin, is_partial

MAX_SEARCH_RESULTS = 100


def get_assets_in_house():
    return with_current_status(
        Asset.objects.defer("moneybird_data", "raw_data")
    ).filter(effective_status__in=STATES_WITH_LOCATION)


class InHouseView(StaffViewMixin, TemplateView):
    """Everything that is physically here, in all locations, with only the essentials."""

    def get_template_names(self):
        if is_partial(self.request):
            return ["partials/in_house_results.html"]
        return ["in_house.html"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        categories = count_by_category(get_assets_in_house())
        query = shorten_registration(self.request.GET.get("q", "").strip())
        context["query"] = query
        context["categories"] = categories
        context["count"] = sum(item["count"] for item in categories)
        if query:
            matches = self.search(query)
            context["groups"] = [{"assets": matches[:MAX_SEARCH_RESULTS]}]
            context["result_count"] = len(matches)
            context["hidden_count"] = max(0, len(matches) - MAX_SEARCH_RESULTS)
        else:
            selected = self.request.GET.get("category", "")
            for item in categories:
                if str(item["category"].pk) == selected:
                    context["selected"] = item
                    context["selected_size"] = self.request.GET.get("size", "")
                    context["groups"] = self.group_by_size(
                        item["category"], context["selected_size"]
                    )
        prefetch_related_objects(
            [asset for group in context.get("groups", []) for asset in group["assets"]],
            "attachments",
        )
        return context

    def load(self, **conditions):
        """The assets in display order: by category, by size and then by name."""
        locations = {location.pk: location for location in get_location_tree()}
        categories, sizes = (
            {
                pk: index
                for index, pk in enumerate(model.objects.values_list("pk", flat=True))
            }
            for model in (Category, Size)
        )
        assets = list(
            get_assets_in_house()
            .filter(**conditions)
            .select_related("category", "collection", "size")
            .order_by()
        )
        for asset in assets:
            if asset.location_id:
                asset.location = locations[asset.location_id]
        return sorted(
            assets,
            key=lambda asset: (
                categories.get(asset.category_id, len(categories)),
                sizes.get(asset.size_id, len(sizes)),
                len(asset.name),
                asset.name,
            ),
        )

    def group_by_size(self, category, size):
        conditions = {"category": category}
        if size.isdecimal() and len(size) < 10:
            conditions["size"] = size
        groups = {}
        for asset in self.load(**conditions):
            groups.setdefault(asset.size, []).append(asset)
        return [{"size": size, "assets": assets} for size, assets in groups.items()]

    def search(self, query):
        """The assets that match all words, starting with those that have the name."""
        labels = get_status_labels()
        query = query.lower()
        number = join_number(query)
        words = query.split()
        matches = []
        for asset in self.load():
            name = asset.name.lower()
            text = " ".join(
                str(part).lower()
                for part in (
                    name,
                    asset.category or "",
                    asset.category.name_singular if asset.category else "",
                    asset.size or "",
                    asset.description,
                    asset.owner_name,
                    asset.location or "",
                    f"#{asset.location_nr}" if asset.location_nr else "",
                    labels.get(asset.effective_status, ""),
                )
            )
            joined = join_number(name)
            if number in joined or all(word in text for word in words):
                rank = 0 if joined == number else 1 if joined.startswith(number) else 2
                matches.append((rank, asset))
        matches.sort(key=lambda match: match[0])
        return [asset for _rank, asset in matches]
