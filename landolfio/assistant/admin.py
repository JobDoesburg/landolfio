from django.contrib import admin

from assistant.models import Problem


@admin.register(Problem)
class ProblemAdmin(admin.ModelAdmin):
    list_display = ("description", "kind", "first_seen", "resolved_at", "is_dismissed")
    list_filter = ("kind", "is_dismissed", ("resolved_at", admin.EmptyFieldListFilter))
    readonly_fields = ("kind", "key", "description", "details", "first_seen")
    raw_id_fields = ("ticket",)

    def has_add_permission(self, request):
        return False
