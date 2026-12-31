from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules
from django.utils.translation import gettext_lazy as _


class MoneybirdConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "moneybird"
    verbose_name = _("Moneybird")
    default = True

    def ready(self):
        """Import the tasks of every app, because only imported tasks are scheduled."""
        autodiscover_modules("tasks")
