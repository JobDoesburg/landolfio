from urllib.parse import urlsplit

import bleach
from django import template
from django.conf import settings
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from markdown import markdown

from assistant.claude import NEW_CONVERSATION
from assistant.explanation import EXPLAIN, UNEXPLAINED, UNSETTLED
from assistant.navigation import OPEN_PAGE
from mcp_server.tools import TOOLS

register = template.Library()

TAGS = "a p br strong em ul ol li code pre table thead tbody tr th td h3 h4 hr".split()


def is_safe_link(url):
    """Only links to Landolfio and Moneybird, so that no data can leak through a link."""
    parts = urlsplit(url)
    if not parts.scheme and not parts.netloc:
        return url.startswith("/")
    own = urlsplit(settings.BASE_URL)
    return parts[:2] in (own[:2], ("https", "moneybird.com"))


def is_allowed(tag, name, value):
    if tag == "a" and name == "href":
        return is_safe_link(value)
    return name == "start" and tag == "ol"


@register.filter
def as_answer(text):
    """The text of Claude with its markup, without images and links to other sites."""
    html = markdown(text, extensions=["tables", "sane_lists", "nl2br"])
    return mark_safe(  # nosec
        bleach.clean(html, tags=TAGS, attributes=is_allowed, strip=True)
    )


@register.filter
def tool_title(name):
    if name == OPEN_PAGE["name"]:
        return _("Open page")
    if name == NEW_CONVERSATION["name"]:
        return _("New conversation")
    if name == EXPLAIN["name"]:
        return _("Explanation")
    return _(TOOLS[name].definition["title"]) if name in TOOLS else name


@register.filter
def result_text(call):
    blocks = call.result or []
    return "\n".join(block["text"] for block in blocks if block["type"] == "text")


@register.filter
def is_explanation(call):
    return call.name == EXPLAIN["name"]


@register.filter
def is_hidden(call):
    """What Claude has to do again does not concern the user."""
    return call.state == "failed" and (
        is_explanation(call) or result_text(call) in (UNEXPLAINED, UNSETTLED)
    )
