"""
Everything about the rental of an asset together, with what still has to be arranged.

Nothing is stored for this. It follows from the statuses, and from the subscriptions,
agreements and invoices on Moneybird, so the statuses work like they always did.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Max, Q, Sum
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _

from accounting.invoices import MIN_DEPOSIT
from accounting.models import Contact, Invoice, Subscription
from inventory.models.asset import ISSUED_STATES, Asset, AssetStates
from inventory.models.status_type import get_status_labels
from inventory.subscriptions import is_not_ended
from inventory_frontend.queries import MAX_DAYS_SUBSCRIPTION_STARTS_EARLY, with_holder
from inventory_frontend.status_actions import ARCHIVED_STATES
from new_rental_customers.models import NewRentalCustomer
from new_rental_customers.requirements import (
    BEFORE_REGISTRATION,
    CHECK,
    DONE,
    MISSING,
    UNKNOWN,
    Requirement,
    check_invoices,
    check_subscription,
    describe_subscription,
    format_date,
    look_up,
    look_up_contract,
)

MAX_NAMES = 10
STARTS_EARLY = timedelta(days=MAX_DAYS_SUBSCRIPTION_STARTS_EARLY)


def describe_forgotten(subscription):
    """A subscription after the rental, in which it stands out that it still runs."""
    start = subscription.start_date
    if subscription.end_date or not start or start > timezone.localdate():
        return describe_subscription(subscription)
    return _("%(name)s, still runs since %(date)s") % {
        "name": subscription.reference,
        "date": format_date(start),
    }


@dataclass
class Rental:
    """The current rental of an asset, or else the last one."""

    asset: Asset
    contact: Contact | None
    since: date | None
    returned_on: date | None = None
    is_rented: bool = True

    @cached_property
    def subscriptions(self):
        """Those of this customer for this asset that did not end yet."""
        if not self.contact:
            return []
        return list(
            self.contact.subscriptions.filter(is_not_ended(), assets__asset=self.asset)
        )

    @cached_property
    def held(self):
        """What the customer has now."""
        if not self.contact:
            return []
        assets = with_holder(Asset.objects.all()).filter(holder_id=self.contact.pk)
        return list(assets.defer("moneybird_data", "raw_data").order_by("name"))

    @cached_property
    def together(self):
        """What is on the same subscription as this asset, like the bow."""
        if not self.contact:
            return []
        links = self.asset.asset_subscriptions.filter(
            subscription__contact=self.contact
        )
        latest = links.order_by("-subscription__start_date", "-pk").first()
        if latest is None:
            return []
        return list(
            with_holder(
                Asset.objects.filter(
                    asset_subscriptions__subscription=latest.subscription_id
                )
            )
            .exclude(pk=self.asset.pk)
            .defer("moneybird_data", "raw_data")
            .order_by("name")
        )

    def check_assets(self):
        label = _("Instruments")
        if self.is_rented:
            names = [asset.name for asset in self.held]
            text = ", ".join(names[:MAX_NAMES])
            if len(names) > MAX_NAMES:
                text += " " + _("and %(count)s more") % {
                    "count": len(names) - MAX_NAMES
                }
            labels = get_status_labels()
            held = {asset.pk for asset in self.held}
            others = [
                _("%(name)s is on the same subscription, but has the status %(status)s")
                % {"name": asset.name, "status": labels[asset.effective_status]}
                for asset in self.together
                if asset.pk not in held
            ]
            state = CHECK if others else DONE
            return Requirement(label, state, "\n".join([text, *others]))

        texts = []
        if self.returned_on and self.asset.current_status in ARCHIVED_STATES:
            status = get_status_labels()[self.asset.current_status]
            texts.append(
                _("%(name)s has the status %(status)s")
                % {"name": self.asset.name, "status": status}
            )
        elif self.returned_on:
            texts.append(
                _("%(name)s is back since %(date)s")
                % {"name": self.asset.name, "date": format_date(self.returned_on)}
            )
        else:
            texts.append(
                _("%(name)s was never set to rented out") % {"name": self.asset.name}
            )
        kept = self.get_kept()
        texts += [
            _("%(name)s is still with the customer") % {"name": asset.name}
            for asset in kept
        ]
        is_right = self.returned_on and not kept
        return Requirement(label, DONE if is_right else CHECK, "\n".join(texts))

    def get_kept(self):
        """What belongs to this rental and is not back, or rented in another way."""
        held = {asset.pk for asset in self.held}
        elsewhere = set(
            self.contact.subscriptions.filter(is_not_ended())
            .exclude(assets__asset=self.asset)
            .values_list("assets__asset", flat=True)
        )
        return [
            asset
            for asset in self.together
            if asset.pk in held and asset.pk not in elsewhere
        ]

    def check_subscription(self):
        if self.is_rented:
            requirement = check_subscription(self.contact, [self.asset])
            others = get_running(self.asset).exclude(contact=self.contact)
            for subscription in others:
                requirement.text += "\n" + _(
                    "%(contact)s has a subscription for this too: %(subscription)s"
                ) % {
                    "contact": subscription.contact,
                    "subscription": describe_subscription(subscription),
                }
                requirement.state = CHECK
            return requirement
        label = _("Subscription")
        if not self.subscriptions:
            return Requirement(label, DONE, _("There is no active subscription."))
        is_stopped = all(item.end_date for item in self.subscriptions)
        return Requirement(
            label,
            DONE if is_stopped else MISSING,
            "\n".join(describe_forgotten(item) for item in self.subscriptions),
            self.subscriptions[0].moneybird_url,
        )

    def check_deposit(self):
        label = _("Deposit")
        if not Invoice.objects.exists():
            text = _("The invoices are not fetched from Moneybird yet.")
            return Requirement(label, UNKNOWN, text)
        invoices = Invoice.objects.filter(
            contact_moneybird_id=self.contact.moneybird_id
        )
        deposit = invoices.aggregate(
            total=Sum("deposit"), date=Max("date", filter=Q(deposit__gt=0))
        )
        total = deposit["total"] or 0
        if total < MIN_DEPOSIT or not deposit["date"]:
            if self.is_rented:
                text = _("No deposit found on the invoices until last night.")
                return Requirement(label, CHECK, text)
            to_return = invoices.filter(deposit__lt=0, unpaid__lt=0).first()
            if to_return:
                text = _("Returned on the invoice of %(date)s, but not paid out yet")
                text %= {"date": format_date(to_return.date)}
                return Requirement(label, CHECK, text, self.contact.moneybird_url)
            return Requirement(label, DONE, _("We have no deposit anymore."))
        text = _("€ %(amount)s, invoiced on %(date)s") % {
            "amount": number_format(total, 2),
            "date": format_date(deposit["date"]),
        }
        url = self.contact.moneybird_url
        if self.is_rented or self.is_still_renter():
            return Requirement(label, DONE, text, url)
        text += ", " + _("no return found on the invoices")
        return Requirement(label, MISSING, text, url)

    def is_still_renter(self):
        """Whether we keep the deposit, because the customer rents something else."""
        others = self.contact.subscriptions.filter(is_not_ended())
        return bool(self.held) or others.exclude(assets__asset=self.asset).exists()

    def check_contract(self):
        if not self.contact.moneybird_id:
            text = _("This contact is not on Moneybird yet.")
            return Requirement(_("Rental agreement"), UNKNOWN, text)
        start = (self.since or timezone.localdate()) - BEFORE_REGISTRATION
        is_over = not self.is_rented
        return look_up_contract(self.contact, [self.asset], start, is_over=is_over)

    def check_mandate(self):
        """Only if the customer chose direct debit on the form, or has it."""
        label = _("Direct debit")
        if self.contact.has_mandate:
            return [Requirement(label, DONE, _("Mandate is active"))]
        ticket = (
            NewRentalCustomer.objects.filter(contact=self.contact)
            .order_by("-date_created")
            .first()
        )
        if ticket is None or not ticket.wants_sepa_mandate:
            return []
        text = _("Wanted, but there is no mandate yet")
        return [Requirement(label, CHECK, text, ticket.get_absolute_url())]

    def check_invoices(self):
        if not self.contact.moneybird_id:
            return []
        return [look_up(_("Invoices"), check_invoices, self.contact)]

    def get_known_requirements(self):
        """What we know without looking it up on Moneybird."""
        if not self.contact:
            text = _("The status does not say who rents this.")
            return [Requirement(_("Customer"), MISSING, text)]
        return [self.check_assets(), self.check_subscription(), self.check_deposit()]

    def get_requirements(self):
        requirements = self.get_known_requirements()
        if self.contact:
            requirements.insert(1, self.check_contract())
            if self.is_rented:
                requirements += self.check_mandate()
            requirements += self.check_invoices()
        return requirements

    @property
    def is_relevant(self):
        """Whether to show this. After the rental only if something is not arranged."""
        return self.is_rented or any(
            item.state in (CHECK, MISSING) for item in self.get_known_requirements()
        )


def get_last_period(asset):
    """The last time that the asset was rented out, as the changes of the status."""
    changes = list(
        asset.status_changes.filter(new_status__isnull=False)
        .select_related("contact")
        .order_by("status_date", "created_at")
    )
    returned_on = None
    while changes and changes[-1].new_status not in ISSUED_STATES:
        returned_on = changes.pop().status_date
    period = []
    contact = None
    while changes and changes[-1].new_status in ISSUED_STATES:
        change = changes.pop()
        if contact and change.contact and change.contact != contact:
            break
        contact = contact or change.contact
        period.insert(0, change)
    if all(change.new_status != AssetStates.ISSUED_RENT for change in period):
        return None, None, None
    return contact, period[0].status_date, returned_on


def get_running(asset):
    """The subscriptions that somebody pays for this asset now, the newest first."""
    return (
        Subscription.objects.filter(
            is_not_ended(), assets__asset=asset, start_date__lte=timezone.localdate()
        )
        .exclude(contact=None)
        .select_related("contact")
        .order_by("-start_date", "-pk")
    )


def get_payer(asset, since, until):
    """Who had the subscription in this period, if the statuses do not say it."""
    subscription = (
        Subscription.objects.filter(
            assets__asset=asset, start_date__range=(since - STARTS_EARLY, until)
        )
        .exclude(contact=None)
        .select_related("contact")
        .order_by("-start_date", "-pk")
        .first()
    )
    return subscription and subscription.contact


def get_rental(asset):
    """The rental of an asset that has its holder, or None if there is none."""
    contact, since, returned_on = get_last_period(asset)
    if asset.current_status in ISSUED_STATES:
        if asset.current_status != AssetStates.ISSUED_RENT:
            return None
        holder = Contact.objects.filter(pk=asset.holder_id).first()
        return Rental(asset, holder, since)

    if since and not contact:
        contact = get_payer(asset, since, returned_on)
    running = get_running(asset).first()
    if running and running.contact != contact:
        if returned_on and running.start_date > returned_on:
            returned_on = None
        contact, since = running.contact, running.start_date
    if not contact:
        return None
    return Rental(asset, contact, since, returned_on, is_rented=False)
