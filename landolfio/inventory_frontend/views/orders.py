from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.utils.translation import gettext as _

from inventory.models.category import Size
from inventory.models.purchase import CURRENCY_SYMBOLS
from inventory.numbers import find_assets_by_number
from inventory.services import lock_assets
from inventory_frontend.filters import parse_decimal
from inventory_frontend.forms import PurchaseLineForm
from inventory_frontend.views.rentals import get_assets

MAX_PRICE = 10**8


class OrderFormMixin:
    """
    A form in which existing assets are picked by their number, each with a price.

    It is saved only once, also if it is sent twice at the same time.
    """

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        try:
            with transaction.atomic():
                picked, unknown = self.get_picked()
                lock_assets(picked)
                return self.show_saved(form) or self.save(form, picked, unknown)
        except IntegrityError:
            response = self.show_saved(form)
            if response is None:
                raise
            return response

    def show_saved(self, form):
        """The page of what this form already added, if it was sent before."""
        saved = form.find_saved()
        if saved is None:
            return None
        messages.warning(
            self.request,
            _(
                "This was already saved. If you changed anything after that, do it here."
            ),
        )
        return redirect(saved)

    def get_picked(self):
        """The assets that were picked with their prices as typed, and unknown numbers."""
        data = self.request.POST
        assets = {str(asset.pk): asset for asset in get_assets(data.getlist("assets"))}
        prices = dict(zip(data.getlist("assets"), data.getlist("asset_price")))
        picked = {asset: prices.get(pk, "") for pk, asset in assets.items()}
        typed, unknown = find_assets_by_number(data.get("numbers", ""))
        for asset in typed:
            picked.setdefault(asset, "")
        return picked, unknown

    def check_picked(self, picked, unknown):
        errors = []
        if unknown:
            errors.append(
                _("We do not know this number: %(names)s")
                % {"names": ", ".join(unknown)}
            )
        for asset, text in picked.items():
            price = parse_decimal(text)
            if text.strip() and (price is None or not 0 <= price < MAX_PRICE):
                errors.append(
                    _("The price of %(name)s is not right.") % {"name": asset.name}
                )
        return errors


def get_size_categories():
    return {
        size.pk: [category.pk for category in size.categories.all()]
        for size in Size.objects.prefetch_related("categories")
    }


def get_line_context(lines=None):
    """What is needed to fill in lines with instruments that have no number yet."""
    choices = PurchaseLineForm.get_choices()
    return {
        "lines": [PurchaseLineForm(choices=choices)] if lines is None else lines,
        "empty_line": PurchaseLineForm(choices=choices),
        "size_categories": get_size_categories(),
        "currency_symbols": CURRENCY_SYMBOLS,
    }
