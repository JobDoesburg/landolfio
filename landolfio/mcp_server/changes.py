"""Keep in the log what somebody did through Claude, and what it was before."""

import json
import logging

from django.core.serializers.json import DjangoJSONEncoder

logger = logging.getLogger(__name__)


def to_json(data):
    return json.dumps(data, cls=DjangoJSONEncoder, ensure_ascii=False)


def find_changes(before, after):
    """The old and new values, and for the timeline what was added and removed."""
    changes = {}
    for name, new in after.items():
        old = before.get(name)
        if old == new:
            continue
        if name == "timeline":
            changes[name] = {
                "removed": [event for event in old if event not in new],
                "added": [event for event in new if event not in old],
            }
        else:
            changes[name] = {"old": old, "new": new}
    return changes


def log_use(user, name, arguments):
    logger.info("%s uses %s: %s", user, name, to_json(arguments))


def log_refusal(user, name, error):
    logger.info("%s could not use %s: %s", user, name, to_json(str(error)))


def log_changes(user, name, before, after):
    logger.info(
        "%s changed with %s: %s", user, name, to_json(find_changes(before, after))
    )
