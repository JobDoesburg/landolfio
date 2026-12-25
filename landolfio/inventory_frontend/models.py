from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class SavedView(models.Model):
    """A combination of list filters that is saved to be used again."""

    name = models.CharField(max_length=100, unique=True, verbose_name=_("name"))
    querystring = models.TextField(blank=True, verbose_name=_("filters"))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="saved_views",
        verbose_name=_("created by"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("created at"))

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return f"{reverse('inventory_frontend:list')}?{self.querystring}"

    class Meta:
        verbose_name = _("saved view")
        verbose_name_plural = _("saved views")
        ordering = ["name"]
