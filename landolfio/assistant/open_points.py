"""What is still open on the page that somebody looks at, without asking Claude."""

from assistant.models import Problem
from assistant.navigation import NAMESPACE, find_page
from inventory.models.asset import Asset
from inventory_frontend.queries import with_holder
from inventory_frontend.rental_file import get_rental
from new_rental_customers.models import NewRentalCustomer
from tickets.models import Ticket

IN_RENTAL = {"not_rented", "without_subscription", "other_renter"}
IN_REGISTRATION = {"without_subscription", "processed_registration"}


def find_subject(url):
    """The ticket or the asset of which somebody looks at the page."""
    found = find_page(url)
    if not found or found[1].namespace != NAMESPACE:
        return None
    match = found[1]
    querysets = {
        "detail": with_holder(Asset.objects.all()),
        "ticket_detail": Ticket.objects.select_subclasses(),
    }
    if match.url_name not in querysets:
        return None
    queryset = querysets[match.url_name]
    return queryset.filter(pk=match.kwargs["pk"]).first()


def find_open_points(subject):
    """
    The problems that the last check found, and that nobody dismissed.

    Without those that the page itself checks for a rental or a registration, because
    the panel takes those over from the page.
    """
    contact = None
    ticket = None
    if isinstance(subject, Ticket):
        names = set(subject.assets.values_list("name", flat=True))
        contact = subject.contact_id
        ticket = subject.pk
        is_registration = isinstance(subject, NewRentalCustomer) and contact
        shown = IN_REGISTRATION if is_registration and not subject.closed else ()
    else:
        names = {subject.name}
        rental = get_rental(subject)
        shown = IN_RENTAL if rental and rental.is_relevant else ()
    problems = Problem.objects.filter(resolved_at=None, is_dismissed=False)
    return [
        problem
        for problem in problems.exclude(kind__in=shown)
        if (ticket and problem.ticket_id == ticket)
        or names.intersection(problem.details["assets"])
        or (contact and problem.details["contact"] == contact)
    ]
