from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from inventory.models.asset import Asset
from inventory.models.location import Location


class LocationCheck(models.Model):
    """A stock check of a location, in which its assets are scanned one by one."""

    location = models.ForeignKey(
        Location,
        on_delete=models.CASCADE,
        related_name="checks",
        verbose_name=_("location"),
    )
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="location_checks",
        verbose_name=_("started by"),
    )
    started_at = models.DateTimeField(auto_now_add=True, verbose_name=_("started at"))
    last_scan_at = models.DateTimeField(
        default=timezone.now, verbose_name=_("last scan at")
    )
    finished_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("finished at")
    )
    scanned_assets = models.ManyToManyField(
        Asset,
        blank=True,
        related_name="location_checks",
        verbose_name=_("scanned assets"),
    )
    missing_assets = models.ManyToManyField(
        Asset, blank=True, related_name="+", verbose_name=_("missing assets")
    )
    unexpected_assets = models.ManyToManyField(
        Asset, blank=True, related_name="+", verbose_name=_("unexpected assets")
    )

    def __str__(self):
        return f"{self.location} ({self.started_at:%d-%m-%Y})"

    def activate(self):
        """Let this be the check to which scanned tags are added."""
        self.last_scan_at = timezone.now()
        self.save(update_fields=["last_scan_at"])

    def scan(self, asset):
        self.scanned_assets.add(asset)
        self.activate()

    def finish(self, missing, unexpected):
        """Finish the check, and keep its result as it is at this moment."""
        self.missing_assets.set(missing)
        self.unexpected_assets.set(unexpected)
        self.finished_at = timezone.now()
        self.save(update_fields=["finished_at"])

    class Meta:
        verbose_name = _("location check")
        verbose_name_plural = _("location checks")
        ordering = ["-started_at"]
