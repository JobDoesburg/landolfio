from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from tickets.models import Ticket


class Conversation(models.Model):
    """What somebody asked the assistant, and what it did."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, verbose_name=_("user")
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("created at"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("updated at"))
    busy_until = models.DateTimeField(null=True, editable=False)
    previous = models.ForeignKey(
        "self",
        null=True,
        editable=False,
        on_delete=models.SET_NULL,
        verbose_name=_("previous conversation"),
    )
    error = models.TextField(blank=True, verbose_name=_("error"))

    class Meta:
        verbose_name = _("conversation")
        verbose_name_plural = _("conversations")
        ordering = ["-updated_at"]
        permissions = [
            ("use_assistant", "Can use the assistant"),
            ("view_bookkeeping", "Can look up the bookkeeping with the assistant"),
            ("change_moneybird", "Can change Moneybird with the assistant"),
        ]

    def __str__(self):
        return f"{self.user} {self.created_at:%d-%m-%Y %H:%M}"


class Message(models.Model):
    """A message in the format of the Claude API, which is never changed afterwards."""

    class Role(models.TextChoices):
        USER = "user"
        ASSISTANT = "assistant"

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="messages"
    )
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.JSONField()
    text = models.TextField(blank=True)
    usage = models.JSONField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("message")
        verbose_name_plural = _("messages")
        ordering = ["pk"]

    def __str__(self):
        return f"{self.role}: {self.text[:50]}"


class ToolCall(models.Model):
    """Something that the assistant looks up, or wants to change."""

    class State(models.TextChoices):
        WAITING = "waiting", _("waiting for approval")
        READY = "ready", _("ready")
        RUNNING = "running", _("running")
        DONE = "done", _("done")
        FAILED = "failed", _("failed")
        DECLINED = "declined", _("declined")

    SETTLED = (State.DONE, State.FAILED, State.DECLINED)

    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="calls")
    tool_use_id = models.CharField(max_length=255)
    name = models.CharField(max_length=100)
    arguments = models.JSONField()
    preview = models.JSONField(null=True)
    state = models.CharField(max_length=10, choices=State.choices)
    result = models.JSONField(null=True)

    class Meta:
        verbose_name = _("action")
        verbose_name_plural = _("actions")
        ordering = ["pk"]

    def __str__(self):
        return self.name


class Problem(models.Model):
    """Something in the administration that does not seem right."""

    kind = models.CharField(max_length=50, verbose_name=_("kind"))
    key = models.CharField(max_length=255, unique=True)
    description = models.TextField(verbose_name=_("description"))
    details = models.JSONField(default=dict)
    first_seen = models.DateTimeField(verbose_name=_("first seen"))
    resolved_at = models.DateTimeField(null=True, verbose_name=_("resolved at"))
    is_dismissed = models.BooleanField(default=False, verbose_name=_("is dismissed"))
    ticket = models.ForeignKey(
        Ticket,
        null=True,
        on_delete=models.SET_NULL,
        related_name="problems",
        verbose_name=_("ticket"),
    )

    class Meta:
        verbose_name = _("problem")
        verbose_name_plural = _("problems")
        ordering = ["kind", "first_seen", "pk"]

    def __str__(self):
        return self.description


class Note(models.Model):
    """Something that the assistant learned, for the conversations of everybody."""

    MAX_LENGTH = 500

    text = models.CharField(max_length=MAX_LENGTH, verbose_name=_("text"))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        verbose_name=_("created by"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("created at"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("updated at"))

    class Meta:
        verbose_name = _("note")
        verbose_name_plural = _("notes")
        ordering = ["pk"]

    def __str__(self):
        return self.text
