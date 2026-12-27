from django.conf import settings
from django.db import models
from django.db.models import SET_NULL
from django.utils.translation import gettext_lazy as _


class TransactionQuerySet(models.QuerySet):
    def current(self):
        """Only what counts now: practice while on trial, and never after that."""
        return self.filter(is_trial=self.model.is_on_trial())


class Transaction(models.Model):
    """
    What a purchase and a sale have in common.

    While a feature is on trial, everything that is entered is only practice. That is
    remembered, so practice never reaches the inventory or Moneybird, not even later.
    """

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("created at"))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=SET_NULL,
        related_name="+",
        verbose_name=_("created by"),
    )
    is_trial = models.BooleanField(default=False, verbose_name=_("is practice"))
    contact = models.ForeignKey(
        "accounting.Contact",
        null=True,
        blank=True,
        on_delete=SET_NULL,
        related_name="%(class)ss",
        verbose_name=_("contact"),
    )
    form_id = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name=_("form ID"),
        help_text=_("To store a form only once, also if it is sent again"),
    )
    notes = models.TextField(blank=True, verbose_name=_("notes"))
    paid_on = models.DateField(null=True, blank=True, verbose_name=_("paid on"))
    finished_on = models.DateField(null=True, blank=True, verbose_name=_("finished on"))
    moneybird_id = models.BigIntegerField(
        null=True, blank=True, unique=True, verbose_name=_("Moneybird ID")
    )
    moneybird_state = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_("Moneybird state"),
        help_text=_("What was the same here and on Moneybird the last time"),
    )

    objects = TransactionQuerySet.as_manager()

    class Meta:
        abstract = True

    @classmethod
    def is_on_trial(cls):
        return cls._meta.model_name in settings.TRIAL_FEATURES

    @property
    def is_current(self):
        """Whether this counts now, and is not left over from before the trial ended."""
        return self.is_trial == self.is_on_trial()
