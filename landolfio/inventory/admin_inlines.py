from django.contrib import admin
from django.forms.models import BaseInlineFormSet
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from inventory.models.attachment import Attachment
from inventory.models.remarks import Remark
from inventory.models.status_change import StatusChange


def is_an_image_path(path: str) -> bool:
    """Return true if the path points to an image."""
    extension = path.split(".")[-1]
    return extension in ("jpg", "jpeg", "png")


class AssetInlineFormSet(BaseInlineFormSet):
    """Lets every row use the asset of the page, instead of fetching it again."""

    def _construct_form(self, i, **kwargs):
        form = super()._construct_form(i, **kwargs)
        form.instance.asset = self.instance
        return form


class AttachmentInlineAdmin(admin.StackedInline):
    """Attachment inline admin."""

    def show_image(self, obj):
        """Show a file as an image if it is one."""
        if is_an_image_path(obj.attachment.name):
            return format_html(
                '<img src="{}" height="600px" loading="lazy"/>', obj.attachment.url
            )
        return _("Not an image")

    show_image.short_description = _("Image")

    model = Attachment
    formset = AssetInlineFormSet
    readonly_fields = ["show_image", "upload_date"]
    extra = 0


class RemarkInline(admin.StackedInline):
    model = Remark
    formset = AssetInlineFormSet
    fields = ["date", "remark"]
    readonly_fields = ["date"]
    extra = 1

    def has_change_permission(self, request, obj=None):
        return False


class StatusChangeInline(admin.TabularInline):
    model = StatusChange
    formset = AssetInlineFormSet
    fields = ["status_date", "new_status", "comments", "created_at"]
    readonly_fields = ["created_at"]
    extra = 1
    ordering = ["-status_date", "-created_at"]
