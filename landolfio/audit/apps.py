from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class AuditConfig(AppConfig):
    name = "audit"
    verbose_name = _("Change log")

    def ready(self):
        """Follow the changes of our models when all apps are ready."""
        # pylint: disable=unused-import,import-outside-toplevel
        from . import signals
        from .registry import register_models

        register_models()
