"""What the user reads before a change: the situation, what was checked and the plan."""

NAME = "explain_situation"
UNEXPLAINED = (
    "Nothing was proposed, because the user does not know why yet. Look up what you did "
    "not check, and propose this again together with explain_situation."
)
UNSETTLED = (
    "The ticket stays open, because not every check in explain_situation is right. Look "
    "up or ask what is open or unknown. Propose the changes that are still needed "
    "without closing the ticket, and propose to update the ticket with what was done and "
    "what is left. Close it after that, when you looked it up again and everything is "
    "right. Closing the ticket is not a check itself."
)
WITHOUT_EXPLANATION = {"remember", "forget"}

EXPLAIN = {
    "name": NAME,
    "description": "Show the user the situation, what you checked and what you propose, "
    "above the changes that you propose in the same message. Changes are refused "
    "without it. The user sees this as it is, so do not repeat it in your answer.",
    "input_schema": {
        "type": "object",
        "properties": {
            "situation": {
                "type": "string",
                "description": "What is going on and how it came about, in a few "
                "sentences, with the dates and names that matter and with links",
            },
            "checks": {
                "type": "array",
                "description": "Everything that has to be right for this to be settled, "
                "one by one, also what is already right, but not the ticket itself. A "
                "ticket can only be closed when all of them are right",
                "items": {
                    "type": "object",
                    "properties": {
                        "subject": {
                            "type": "string",
                            "description": "Such as the subscription or the deposit",
                        },
                        "state": {
                            "type": "string",
                            "enum": ["right", "proposed", "open", "unknown"],
                            "description": "right when you saw it, or when the user "
                            "says so and nothing contradicts it; proposed when the changes in this "
                            "message solve it; open when something else still has to be "
                            "done; unknown when you could not check it",
                        },
                        "finding": {
                            "type": "string",
                            "description": "What you found, in one sentence",
                        },
                    },
                    "required": ["subject", "state", "finding"],
                    "additionalProperties": False,
                },
            },
            "plan": {
                "type": "string",
                "description": "What you propose, why that solves it, and what is still "
                "open after that",
            },
        },
        "required": ["situation", "checks", "plan"],
        "additionalProperties": False,
    },
}


def closes_ticket(name, arguments):
    return name == "update_ticket" and arguments.get("closed") is True


def is_settled(arguments):
    checks = arguments["checks"]
    return bool(checks) and all(
        isinstance(check, dict) and check.get("state") == "right" for check in checks
    )


def is_complete(arguments):
    return all(
        isinstance(arguments.get(name), str) and arguments[name].strip()
        for name in ("situation", "plan")
    ) and isinstance(arguments.get("checks"), list)
