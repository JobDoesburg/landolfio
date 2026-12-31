"""What probably solves a problem, for the problems for which the dates make that clear."""

from django.utils import timezone
from django.utils.translation import gettext as _

from inventory.models.asset import REPAIR_STATES, AssetStates
from inventory.models.asset_on_document_line import AssetSubscription


def make_solution(text, tool=None, **arguments):
    """A solution. Without a tool, somebody has to do it on Moneybird."""
    return {"text": text, "tool": tool, "arguments": arguments}


def rent_out(asset, subscription):
    return make_solution(
        _(
            "The status of %(asset)s is from before the subscription, so the handout was "
            "probably never processed. Set it to rented out to %(contact)s since %(date)s."
        )
        % {
            "asset": asset.name,
            "contact": subscription.contact,
            "date": f"{subscription.start_date:%d-%m-%Y}",
        },
        "change_status",
        number=asset.name,
        status=AssetStates.ISSUED_RENT.value,
        date=subscription.start_date.isoformat(),
        contact=subscription.contact_id,
    )


def stop_subscription(asset, subscription):
    return make_solution(
        _(
            "The status of %(asset)s changed on %(date)s, after the subscription started. "
            "Stop the subscription of %(contact)s on Moneybird if it was forgotten."
        )
        % {
            "asset": asset.name,
            "date": f"{asset.status_since:%d-%m-%Y}",
            "contact": subscription.contact,
        }
    )


def solve_not_rented(asset, subscriptions):
    if len(subscriptions) != 1 or not asset.status_since:
        return None
    subscription = subscriptions[0]
    is_here = asset.effective_status == AssetStates.AVAILABLE
    if asset.status_since > subscription.start_date:
        return stop_subscription(asset, subscription) if is_here else None
    if asset.status_since < subscription.start_date and (
        is_here or asset.effective_status in REPAIR_STATES
    ):
        return rent_out(asset, subscription)
    return None


def solve_other_renter(asset, holder, subscriptions):
    """Nothing for people with the same last name, because a parent may pay."""
    if len(subscriptions) != 1 or not asset.status_since or not holder:
        return None
    subscription = subscriptions[0]
    names = [
        (contact.last_name or "").strip().lower()
        for contact in (holder, subscription.contact)
    ]
    if names[0] == names[1]:
        return None
    if asset.status_since < subscription.start_date:
        return rent_out(asset, subscription)
    if asset.status_since > subscription.start_date:
        return stop_subscription(asset, subscription)
    return None


def solve_without_subscription(asset):
    """The subscription of this customer ended, so the instrument may be back."""
    if not asset.status_since or not asset.latest_contact_id:
        return None
    link = (
        AssetSubscription.objects.filter(
            asset=asset,
            subscription__contact=asset.latest_contact_id,
            subscription__end_date__gt=asset.status_since,
            subscription__end_date__lt=timezone.localdate(),
        )
        .select_related("subscription")
        .order_by("subscription__end_date")
        .last()
    )
    if link is None:
        return None
    end_date = link.subscription.end_date
    return make_solution(
        _(
            "The subscription ended on %(date)s. If %(asset)s is back, set it to "
            "available since then."
        )
        % {"asset": asset.name, "date": f"{end_date:%d-%m-%Y}"},
        "change_status",
        number=asset.name,
        status=AssetStates.AVAILABLE.value,
        date=end_date.isoformat(),
    )


def close_ticket(ticket):
    return make_solution(
        _("Close ticket %(ticket)s.") % {"ticket": ticket.pk},
        "update_ticket",
        id=ticket.pk,
        closed=True,
    )
