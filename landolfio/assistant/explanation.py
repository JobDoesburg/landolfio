"""What the user reads before a change: the situation, what was checked and the plan."""

NAME = "explain_situation"
UNEXPLAINED = (
    "Nothing was proposed, because the user does not know why yet. Look up what you did "
    "not check, and propose this again together with explain_situation."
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
                "one by one, also what is already right",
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
                            "description": "right; proposed when the changes in this "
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


def is_complete(arguments):
    return all(
        isinstance(arguments.get(name), str) and arguments[name].strip()
        for name in ("situation", "plan")
    ) and isinstance(arguments.get("checks"), list)
