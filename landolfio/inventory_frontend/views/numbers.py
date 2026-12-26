from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views import View

from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.purchase import Purchase
from inventory.numbers import get_next_numbers, suggest_numbers
from inventory.purchasing import get_used_numbers
from inventory_frontend.views.mixins import StaffViewMixin

MAX_NUMBERS = 100


class NextNumbersView(StaffViewMixin, View):
    """The numbers that follow a number, to number a whole delivery at once."""

    def get(self, request):
        count = request.GET.get("count", "")
        if not count.isdecimal() or not 0 < int(count) <= MAX_NUMBERS:
            return JsonResponse([], safe=False)
        start = request.GET.get("start", "").upper()[:50]
        numbers = get_next_numbers(start, int(count), get_used_numbers())
        return JsonResponse(numbers, safe=False)


class SuggestedNumbersView(StaffViewMixin, View):
    """The numbers that a new instrument of this kind probably gets."""

    def get(self, request):
        def find(model):
            pk = request.GET.get(model._meta.model_name, "")
            if not pk.isdecimal() or len(pk) > 9:
                return None
            return get_object_or_404(model, pk=pk)

        category = find(Category)
        if category is None:
            return JsonResponse([], safe=False)
        used = None if Purchase.is_on_trial() else get_used_numbers()
        suggestions = suggest_numbers(category, find(Size), find(Collection), used)
        return JsonResponse(suggestions, safe=False)
