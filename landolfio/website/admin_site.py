from django.contrib.admin import AdminSite
from django.utils.translation import gettext_lazy as _

APP_ORDER = [
    "inventory",
    "tickets",
    "new_customers",
    "new_rental_customers",
    "accounting",
    "moneybird",
    "ninox_import",
    "auditlog",
    "auth",
    "django_otp_webauthn",
    "sites",
    "django_scheduled_tasks",
    "django_tasks_database",
    "scantags",
]
APP_NAMES = {
    "auditlog": _("Change log"),
    "django_otp_webauthn": _("Passkeys"),
    "django_scheduled_tasks": _("Scheduled tasks"),
    "django_tasks_database": _("Background tasks"),
}
MODEL_NAMES = {
    "WebAuthnCredential": _("Passkeys"),
    "LogEntry": _("Changes"),
    "ScheduledTaskRunLog": _("Scheduled tasks"),
    "DBTaskResult": _("Background tasks"),
}


class LandolfioAdminSite(AdminSite):
    site_title = "Landolfio"
    site_header = "Landolfio"
    index_title = _("Admin")

    def get_app_list(self, request, app_label=None):
        """List our own apps first, and give the technical ones a readable name."""
        app_list = super().get_app_list(request, app_label)
        for app in app_list:
            app["name"] = APP_NAMES.get(app["app_label"], app["name"])
            for model in app["models"]:
                model["name"] = MODEL_NAMES.get(model["object_name"], model["name"])
        order = {label: index for index, label in enumerate(APP_ORDER)}
        return sorted(app_list, key=lambda app: order.get(app["app_label"], len(order)))
