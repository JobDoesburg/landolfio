"""
Finding what does not seem right in the administration.

The rules are queries, so they miss nothing and always give the same result. Claude is
only needed to find out what is really going on.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.db.models import Max, Q, Sum
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounting.invoices import MIN_DEPOSIT
from accounting.models import Contact, Invoice, Subscription
from assistant.models import Problem
from assistant.solutions import (
    close_ticket,
    solve_not_rented,
    solve_other_renter,
    solve_without_subscription,
)
from inventory.models.asset import ISSUED_STATES, Asset, AssetStates
from inventory.models.remarks import Remark
from inventory.models.status_type import StatusType, get_status_labels
from inventory.numbers import get_asset_numbers, match_numbers
from inventory.subscriptions import (
    get_rented_by_subscription,
    get_upcoming_subscriptions,
    is_not_ended,
)
from inventory_frontend.queries import warning_condition, with_current_status
from inventory_frontend.rentals import describe_renters, get_open_renters
from tickets.models import Ticket, TicketType

RENTAL_WORDS = re.compile(r"\b(verhuurd|gehuurd|huurt|huurder)\b", re.IGNORECASE)
TICKET_TYPE = "Controle"
# The deposit can be on an invoice before there is a subscription
NEW_RENTER = timedelta(days=14)


@dataclass
class Found:
    key: str
    description: str
    assets: list = field(default_factory=list)
    contact: int | None = None
    ticket: int | None = None
    solution: dict | None = None

    @property
    def details(self):
        return {
            "assets": self.assets,
            "contact": self.contact,
            "ticket": self.ticket,
            "solution": self.solution,
        }


def get_assets():
    return with_current_status(Asset.objects.all()).defer("moneybird_data", "raw_data")


def find_not_rented():
    """Instruments for which somebody pays, while they are not handed out here."""
    subscriptions = get_rented_by_subscription()
    labels = get_status_labels()
    assets = get_assets().filter(pk__in=subscriptions)
    for asset in assets.exclude(effective_status__in=ISSUED_STATES):
        for subscription in subscriptions[asset.pk]:
            yield Found(
                f"{asset.pk}:{subscription.pk}",
                _(
                    "%(asset)s has the status %(status)s, but %(contact)s has a running "
                    "subscription for it since %(date)s."
                )
                % {
                    "asset": asset.name,
                    "status": labels.get(asset.effective_status, "?"),
                    "contact": subscription.contact,
                    "date": f"{subscription.start_date:%d-%m-%Y}",
                },
                [asset.name],
                subscription.contact_id,
                solution=solve_not_rented(asset, subscriptions[asset.pk]),
            )


def find_without_subscription():
    subscriptions = get_rented_by_subscription()
    assets = get_assets().filter(effective_status=AssetStates.ISSUED_RENT)
    upcoming = get_upcoming_subscriptions()
    assets = [
        asset
        for asset in assets.exclude(pk__in=subscriptions)
        if not any(
            asset.latest_contact_id in (None, subscription.contact_id)
            for subscription in upcoming[asset.pk]
        )
    ]
    contacts = Contact.objects.in_bulk({a.latest_contact_id for a in assets} - {None})
    for asset in assets:
        contact = contacts.get(asset.latest_contact_id)
        yield Found(
            str(asset.pk),
            _(
                "%(asset)s is rented out to %(contact)s, but there is no running "
                "subscription for it."
            )
            % {"asset": asset.name, "contact": contact or _("an unknown customer")},
            [asset.name],
            asset.latest_contact_id,
            solution=solve_without_subscription(asset),
        )


def find_other_renter():
    subscriptions = get_rented_by_subscription()
    assets = get_assets().filter(
        pk__in=subscriptions,
        effective_status__in=ISSUED_STATES,
        latest_contact_id__isnull=False,
    )
    contacts = Contact.objects.in_bulk({asset.latest_contact_id for asset in assets})
    for asset in assets:
        payers = {item.contact_id: item.contact for item in subscriptions[asset.pk]}
        if asset.latest_contact_id in payers:
            continue
        yield Found(
            f"{asset.pk}:{asset.latest_contact_id}",
            _(
                "%(asset)s is handed out to %(contact)s, but the running subscription "
                "is of %(payer)s."
            )
            % {
                "asset": asset.name,
                "contact": contacts.get(asset.latest_contact_id),
                "payer": ", ".join(str(payer) for payer in payers.values()),
            },
            [asset.name],
            asset.latest_contact_id,
            solution=solve_other_renter(
                asset, contacts.get(asset.latest_contact_id), subscriptions[asset.pk]
            ),
        )


def find_unknown_numbers():
    numbers = get_asset_numbers()
    today = timezone.localdate()
    running = Subscription.objects.filter(is_not_ended(), start_date__lte=today)
    for subscription in running.select_related("contact").prefetch_related("assets"):
        unknown = match_numbers(subscription.reference, numbers)[1]
        if subscription.assets.all() and not unknown:
            continue
        yield Found(
            str(subscription.pk),
            _(
                "The running subscription of %(contact)s has the reference "
                '"%(reference)s", in which not every number belongs to an instrument.'
            )
            % {
                "contact": subscription.contact,
                "reference": subscription.reference,
            },
            contact=subscription.contact_id,
        )


def find_contradicting_remarks():
    """Instruments that are here, while a later remark is about somebody who rents it."""
    archived = StatusType.objects.filter(is_archived=True).values("slug")
    assets = (
        get_assets()
        .exclude(effective_status__in=[*ISSUED_STATES])
        .exclude(effective_status__in=archived)
        .exclude(pk__in=get_rented_by_subscription())
        .in_bulk()
    )
    remarks = Remark.objects.filter(asset__in=assets, date__isnull=False)
    latest = {remark.asset_id: remark for remark in remarks.order_by("date", "pk")}
    for remark in latest.values():
        asset = assets[remark.asset_id]
        is_later = not asset.status_since or remark.date > asset.status_since
        if not is_later or not RENTAL_WORDS.search(remark.remark):
            continue
        yield Found(
            f"{asset.pk}:{remark.pk}",
            _(
                "%(asset)s is not handed out, but a later remark of %(date)s says: "
                '"%(remark)s"'
            )
            % {
                "asset": asset.name,
                "date": f"{remark.date:%d-%m-%Y}",
                "remark": remark.remark.strip()[:300],
            },
            [asset.name],
        )


def find_duplicate_contacts():
    """Contacts with the same name, and something else that is the same."""
    groups = defaultdict(list)
    for contact in Contact.objects.exclude(moneybird_id=None).order_by("pk"):
        name = " ".join(str(contact).lower().split())
        for kind, value in (
            ("email", contact.email or contact.send_invoices_to_email),
            ("phone", re.sub(r"\D", "", contact.phone or "")[-9:]),
            ("zip_code", contact.zip_code),
        ):
            if value:
                key = (name, kind, value.replace(" ", "").lower())
                groups[key].append(contact)
    found = {
        tuple(contact.pk for contact in contacts): contacts
        for contacts in groups.values()
        if len(contacts) > 1
    }
    for pks, contacts in found.items():
        if any(set(pks) < set(others) for others in found):
            continue
        yield Found(
            ":".join(map(str, pks)),
            _("%(contact)s is in Moneybird %(count)s times.")
            % {"contact": contacts[0], "count": len(contacts)},
            contact=contacts[0].pk,
        )


def find_processed_registrations():
    for ticket in describe_renters(
        get_open_renters().select_related("contact").prefetch_related("assets")
    ):
        is_processed = ticket.items and all(
            item["kind"] == "rented" for item in ticket.items
        )
        if is_processed and not ticket.unknown_text:
            names = [item["asset"].name for item in ticket.items]
            yield Found(
                str(ticket.pk),
                _(
                    "Ticket %(ticket)s of %(contact)s is still open, but everything on "
                    "it is already rented out to this customer: %(assets)s."
                )
                % {
                    "ticket": ticket.pk,
                    "contact": ticket.contact,
                    "assets": ", ".join(names),
                },
                names,
                ticket.contact_id,
                ticket.pk,
                close_ticket(ticket),
            )


def find_unreturned_deposits():
    """Customers who have nothing of us anymore, while we still have their deposit."""
    renters = Subscription.objects.filter(is_not_ended()).exclude(contact=None)
    holders = get_assets().filter(
        effective_status__in=ISSUED_STATES, latest_contact_id__isnull=False
    )
    invoices = Invoice.objects.order_by().values("contact_moneybird_id")
    deposits = {
        item["contact_moneybird_id"]: item
        for item in invoices.annotate(
            total_deposit=Sum("deposit"),
            total_unpaid=Sum("unpaid"),
            paid_on=Max("date", filter=Q(deposit__gt=0)),
        ).filter(
            total_deposit__gte=MIN_DEPOSIT,
            paid_on__lt=timezone.localdate() - NEW_RENTER,
        )
    }
    contacts = (
        Contact.objects.filter(moneybird_id__in=deposits)
        .exclude(pk__in=renters.values("contact"))
        .exclude(pk__in=holders.values("latest_contact_id"))
    )
    for contact in contacts:
        item = deposits[contact.moneybird_id]
        description = _(
            "%(contact)s has no running subscription, but we still have a deposit of "
            "€ %(deposit)s, paid on %(date)s."
        ) % {
            "contact": contact,
            "deposit": number_format(item["total_deposit"], 2),
            "date": f"{item['paid_on']:%d-%m-%Y}",
        }
        if item["total_unpaid"] > 0:
            description += " " + _(
                "The customer still has to pay € %(unpaid)s of invoices."
            ) % {"unpaid": number_format(item["total_unpaid"], 2)}
        yield Found(str(contact.pk), description, contact=contact.pk)


def find_different_disposals():
    """Instruments that are sold or amortized here, but not on Moneybird, or vice versa."""
    labels = get_status_labels()
    for asset in get_assets().filter(warning_condition("status_mismatch")):
        if asset.disposal:
            description = _(
                "%(asset)s has the status %(status)s, but on Moneybird it is disposed "
                "of as %(reason)s."
            )
        else:
            description = _(
                "%(asset)s has the status %(status)s, but on Moneybird it is not "
                "disposed of."
            )
        yield Found(
            f"{asset.pk}:{asset.effective_status}:{asset.disposal or ''}",
            description
            % {
                "asset": asset.name,
                "status": labels.get(asset.effective_status, "?"),
                "reason": asset.get_disposal_display(),
            },
            [asset.name],
        )


@dataclass
class Check:
    label: str
    find: callable
    advice: str
    has_automatic_tickets: bool = True


CHECKS = {
    "not_rented": Check(
        gettext_lazy("Subscription, but not rented out"),
        find_not_rented,
        gettext_lazy(
            "Change the status to rented out from the day on which it started, or stop "
            "the subscription if the instrument is back."
        ),
    ),
    "without_subscription": Check(
        gettext_lazy("Rented out without a subscription"),
        find_without_subscription,
        gettext_lazy(
            "Check whether the customer still has it. If so, create a subscription on "
            "Moneybird, or else change the status."
        ),
    ),
    "other_renter": Check(
        gettext_lazy("Somebody else pays"),
        find_other_renter,
        gettext_lazy(
            "Check who has the instrument, and correct the one that is wrong."
        ),
    ),
    "unknown_numbers": Check(
        gettext_lazy("Unknown number on a subscription"),
        find_unknown_numbers,
        gettext_lazy("Correct the reference of the subscription on Moneybird."),
    ),
    "contradicting_remark": Check(
        gettext_lazy("Remark and status contradict"),
        find_contradicting_remarks,
        gettext_lazy("Read the timeline, and correct the status if it is wrong."),
    ),
    "duplicate_contact": Check(
        gettext_lazy("Duplicate contact"),
        find_duplicate_contacts,
        gettext_lazy("Merge the contacts on Moneybird."),
    ),
    "processed_registration": Check(
        gettext_lazy("Registration that is already processed"),
        find_processed_registrations,
        gettext_lazy("Close the ticket."),
    ),
    "unreturned_deposit": Check(
        gettext_lazy("Deposit not returned"),
        find_unreturned_deposits,
        gettext_lazy(
            "Check that everything is back. Then return the deposit with a credit "
            "invoice on Moneybird, minus damage and unpaid invoices."
        ),
    ),
    "different_disposal": Check(
        gettext_lazy("Sold or amortized, but not the same on Moneybird"),
        find_different_disposals,
        gettext_lazy(
            "Read the timeline to find out which one is right. Then correct the status, "
            "or how it is disposed of on Moneybird."
        ),
        has_automatic_tickets=False,
    ),
}


def close_solved_tickets():
    """Close the tickets of which all problems are solved."""
    problems = Problem.objects.exclude(ticket=None)
    tickets = Ticket.objects.filter(closed=False, pk__in=problems.values("ticket"))
    unsolved = problems.filter(resolved_at=None).values("ticket")
    for ticket in tickets.exclude(pk__in=unsolved):
        ticket.close()


def update_problems():
    """Do all checks, and remember since when each problem exists."""
    now = timezone.now()
    with transaction.atomic():
        known = {problem.key: problem for problem in Problem.objects.all()}
        for kind, check in CHECKS.items():
            for found in check.find():
                key = f"{kind}:{found.key}"
                problem = known.pop(key, None) or Problem(key=key, first_seen=now)
                if problem.resolved_at:
                    problem.first_seen = now
                    problem.resolved_at = None
                    problem.is_dismissed = False
                    if problem.ticket and problem.ticket.closed:
                        problem.ticket = None
                problem.kind = kind
                problem.description = found.description
                problem.details = found.details
                problem.save()
        solved = [item.pk for item in known.values() if not item.resolved_at]
        Problem.objects.filter(pk__in=solved).update(resolved_at=now)
        close_solved_tickets()


def get_open_problems():
    """The problems for which nobody did anything yet."""
    return Problem.objects.filter(
        resolved_at=None, is_dismissed=False, ticket=None
    ).order_by("first_seen", "pk")


def create_ticket(problem, user=None, description=""):
    """Add a ticket for a problem, unless there is one already."""
    solution = problem.details.get("solution")
    advice = solution["text"] if solution else CHECKS[problem.kind].advice
    with transaction.atomic():
        problem = Problem.objects.select_for_update().get(pk=problem.pk)
        if problem.ticket:
            return problem.ticket
        ticket = Ticket.objects.create(
            ticket_type=TicketType.objects.get_or_create(name=TICKET_TYPE)[0],
            description=description or f"{problem.description}\n\n{advice}",
            contact=Contact.objects.filter(pk=problem.details["contact"]).first(),
            created_by=user,
        )
        ticket.assets.set(Asset.objects.filter(name__in=problem.details["assets"]))
        problem.ticket = ticket
        problem.save(update_fields=["ticket"])
    return ticket
