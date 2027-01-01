"""What Claude can do with the things that do not seem right."""

from django.conf import settings

from assistant.checks import (
    CHECKS,
    create_ticket,
    get_open_problems,
    update_problems,
)
from assistant.models import Problem
from mcp_server.tools.base import ToolError, tool

PAGE_SIZE = 25
PERMISSION = "assistant.use_assistant"
ID = {"type": "integer", "description": "The id of the problem"}


def get_problem_or_error(pk):
    problem = Problem.objects.filter(pk=pk).select_related("ticket").first()
    if problem is None:
        raise ToolError(f"There is no problem {pk}.")
    if problem.resolved_at:
        raise ToolError(f"Problem {pk} is already solved.")
    return problem


@tool(
    "Check for problems",
    {
        "kind": {"type": "string", "enum": list(CHECKS)},
        "page": {"type": "integer"},
    },
    permission=PERMISSION,
    readOnlyHint=True,
)
def find_problems(kind=None, page=1):
    """
    Check the administration now, and give what does not seem right and has no ticket
    yet, 25 on a page. These are only signs: look at the asset, the tickets and the
    invoices to find out what is really going on.
    """
    update_problems()
    problems = get_open_problems()
    counts = {name: problems.filter(kind=name).count() for name in CHECKS}
    if kind:
        problems = problems.filter(kind=kind)
    start = (max(page, 1) - 1) * PAGE_SIZE
    return {
        "counts": counts,
        "page": max(page, 1),
        "problems": [
            {
                "id": problem.pk,
                "kind": problem.kind,
                "description": problem.description,
                "usual_solution": str(CHECKS[problem.kind].advice),
                "since": problem.first_seen,
                **problem.details,
            }
            for problem in problems[start : start + PAGE_SIZE]
        ],
    }


@tool(
    "Create ticket for problem",
    {
        "problem": ID,
        "description": {
            "type": "string",
            "description": "In Dutch: what is wrong, how you know, and what to do",
        },
    },
    ["problem", "description"],
    with_user=True,
    permission=PERMISSION,
)
def create_problem_ticket(user, problem, description):
    """
    Add a ticket for a problem that find_problems gave. It is closed automatically when
    the problem is solved.
    """
    problem = get_problem_or_error(problem)
    if problem.ticket:
        raise ToolError(f"There is already a ticket for this: {problem.ticket_id}.")
    if problem.details["ticket"]:
        raise ToolError("Close the ticket that this is about with update_ticket.")
    ticket = create_ticket(problem, user, description)
    return {
        "id": ticket.pk,
        "url": f"{settings.BASE_URL}{ticket.get_absolute_url()}",
    }


@tool(
    "Ignore problem",
    {"problem": ID},
    ["problem"],
    permission=PERMISSION,
    idempotentHint=True,
)
def dismiss_problem(problem):
    """Do not show a problem anymore, because it is right after all."""
    problem = get_problem_or_error(problem)
    problem.is_dismissed = True
    problem.save(update_fields=["is_dismissed"])
    return {"id": problem.pk, "is_dismissed": True}
