from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.utils.translation import gettext as _

from inventory.subscriptions import get_not_stopped
from inventory_frontend.context_processors import is_customer_mode
from inventory_frontend.names import join_names
from new_rental_customers.requirements import describe_subscription


class StaffViewMixin(LoginRequiredMixin):
    """Views with internal information, that are not available in customer mode."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and is_customer_mode(request):
            return redirect("inventory_frontend:list")
        return super().dispatch(request, *args, **kwargs)


def is_partial(request):
    return request.htmx and not request.htmx.history_restore_request


def warn_about_later_status(request, assets):
    """Tell that a status change is only added to the history of these assets."""
    messages.warning(
        request,
        _(
            "Added to the history, but the current status stays the same because there "
            "is a status change with a later date: %(names)s"
        )
        % {"names": join_names([asset.name for asset in assets])},
    )


def describe_not_stopped(assets):
    """What may have to be stopped on Moneybird for assets that just came back."""
    return [
        {
            "contact": subscription.contact,
            "text": describe_subscription(subscription),
            "url": subscription.moneybird_url,
        }
        for subscription in get_not_stopped(assets)
    ]


def warn_about_subscriptions(request, assets):
    subscriptions = describe_not_stopped(assets)
    if subscriptions:
        text = render_to_string(
            "partials/subscription_warning.html", {"not_stopped": subscriptions}
        )
        messages.warning(request, text)
