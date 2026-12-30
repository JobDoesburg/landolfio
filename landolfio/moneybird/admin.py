from django.contrib import admin
from django.utils.html import format_html


class MoneybirdResourceModelAdmin(admin.ModelAdmin):
    """Shows a copy of something on Moneybird, which can only be changed there."""

    def has_add_permission(self, *args, **kwargs):
        return False

    def has_change_permission(self, *args, **kwargs):
        return False

    def has_delete_permission(self, *args, **kwargs):
        return False

    @admin.display(description="View on Moneybird")
    def view_on_moneybird(self, obj):
        url = obj.moneybird_url
        if url is None:
            return None
        return format_html(
            '<a class="button small" href="{}" target="_blank" style="white-space: nowrap;">View on Moneybird</a>',
            url,
        )
