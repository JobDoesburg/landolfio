import hashlib
import os

import shortuuid
from django.db import models
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from inventory.models.asset import Asset

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff")


def attachments_directory_path(instance, filename):
    filename, extension = os.path.splitext(filename)
    return f"inventory/attachments/{instance.asset.id}/{instance.asset.name}-{filename}-{shortuuid.random(length=8)}{extension}"


class Attachment(models.Model):
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        verbose_name=_("asset"),
        related_name="attachments",
    )
    attachment = models.FileField(
        upload_to=attachments_directory_path,
        verbose_name=_("attachment"),
        max_length=255,
    )
    thumbnail = models.FileField(
        verbose_name=_("thumbnail"),
        max_length=300,
        blank=True,
        editable=False,
    )
    upload_date = models.DateField(
        auto_now_add=True, verbose_name=_("upload date"), max_length=255
    )
    created_at = models.DateTimeField(
        auto_now_add=True, null=True, verbose_name=_("created at")
    )
    upload_id = models.UUIDField(
        verbose_name=_("upload id"),
        null=True,
        blank=True,
        unique=True,
        editable=False,
        help_text=_("Starts with the time, to recognize a file that is sent again"),
    )
    order = models.PositiveIntegerField(
        default=0,
        verbose_name=_("order"),
        help_text=_("Order in which attachments are displayed"),
    )

    def __str__(self):
        return f"{self.attachment} {_('from')} {self.asset}"

    @property
    def filename(self):
        return os.path.basename(self.attachment.name)

    def is_added_before(self, other):
        """Whether somebody added this file earlier, as upload ids start with the time."""
        return bool(
            self.upload_id and other.upload_id and self.upload_id < other.upload_id
        )

    @property
    def is_image(self):
        return self.attachment.name.lower().endswith(IMAGE_EXTENSIONS)

    @property
    def thumbnail_url(self):
        if not self.is_image:
            return static("img/page.jpg")
        url = reverse(
            "inventory_frontend:attachment_thumbnail", args=[self.asset_id, self.pk]
        )
        version = hashlib.sha256(self.attachment.name.encode()).hexdigest()[:8]
        return f"{url}?v={version}"

    class Meta:
        verbose_name = _("attachment")
        verbose_name_plural = _("attachments")
        ordering = ["order", "upload_date"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.attachment:
            self._orig_image = self.attachment.name
        else:
            self._orig_image = None

    def delete(self, using=None, keep_parents=False):
        if self.attachment.name:
            self.attachment.storage.delete(self.attachment.name)
        if self.thumbnail:
            self.thumbnail.storage.delete(self.thumbnail.name)
        return super().delete(using, keep_parents)

    def save(self, **kwargs):
        orig_thumbnail = None
        if self._orig_image and self._orig_image != self.attachment.name:
            orig_thumbnail = self.thumbnail.name
            self.thumbnail = ""

        super().save(**kwargs)
        storage = self.attachment.storage

        if self._orig_image and self._orig_image != self.attachment.name:
            storage.delete(self._orig_image)
            self._orig_image = None
        if orig_thumbnail:
            self.thumbnail.storage.delete(orig_thumbnail)
