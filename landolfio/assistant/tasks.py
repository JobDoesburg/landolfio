import logging
from datetime import timedelta

from django.conf import settings
from django.tasks import task
from django.utils import timezone
from django_scheduled_tasks import cron_task

from assistant.checks import CHECKS, create_ticket, get_open_problems, update_problems
from assistant.claude import AssistantError, investigate

# Somebody may still be busy with processing a rental, so not every problem is one
MIN_AGE = timedelta(days=1)
MAX_TICKETS_PER_DAY = 10
MAX_TICKETS_PER_RUN = 3

QUESTION = """An automatic check of the administration found this:

{description}

Find out what is going on with the tools: read the timeline of the asset, the tickets, \
the subscriptions and the invoices. Then write the text of a ticket for a colleague, in \
Dutch and in at most 120 words: what is wrong, how you know that, and what has to be \
done. Say it when you are not sure. Give only the text of the ticket, without a heading \
and without markup."""

logger = logging.getLogger(__name__)


def describe_problem(problem):
    """The text for a ticket by Claude, or nothing if that does not work."""
    if not settings.ASSISTANT_ENABLED:
        return ""
    try:
        return investigate(QUESTION.format(description=problem.description))
    except AssistantError as e:
        logger.warning("Could not investigate problem %s: %s", problem.pk, e)
        return ""


def create_tickets():
    now = timezone.now()
    recent = get_open_problems().model.objects.filter(
        ticket__date_created__gte=now - timedelta(days=1), ticket__created_by=None
    )
    left = MAX_TICKETS_PER_DAY - recent.count()
    kinds = [kind for kind, check in CHECKS.items() if check.has_automatic_tickets]
    problems = get_open_problems().filter(
        first_seen__lte=now - MIN_AGE, details__ticket=None, kind__in=kinds
    )
    for problem in problems[: max(0, min(left, MAX_TICKETS_PER_RUN))]:
        create_ticket(problem, description=describe_problem(problem))


@cron_task(cron_schedule="45 * * * *")
@task
def check_for_problems(**kwargs):
    """Look every hour for what does not seem right."""
    update_problems()
    if settings.ASSISTANT_AUTOMATIC_TICKETS:
        create_tickets()
