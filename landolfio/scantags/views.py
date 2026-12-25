from datetime import timedelta

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from inventory.models.location_check import LocationCheck
from scantags.models import ScanTag

ACTIVE_CHECK_PERIOD = timedelta(hours=1)


def get_active_location_check(user):
    """The stock check that the user is currently scanning assets for, if any."""
    return (
        LocationCheck.objects.filter(
            started_by=user,
            finished_at__isnull=True,
            last_scan_at__gte=timezone.now() - ACTIVE_CHECK_PERIOD,
        )
        .order_by("-last_scan_at")
        .first()
    )


@staff_member_required
def tag_scan_view(request, *args, **kwargs):
    tag_id = kwargs.get("id")
    try:
        scan_tag = ScanTag.objects.get(id=tag_id)
        if scan_tag.asset:
            check = get_active_location_check(request.user)
            if check:
                check.scan(scan_tag.asset)
                messages.success(
                    request, _("{} is scanned.").format(scan_tag.asset.name)
                )
                return redirect("inventory_frontend:location_check", pk=check.pk)
            return redirect(
                reverse("inventory_frontend:detail", args=[scan_tag.asset_id])
            )
        else:
            messages.warning(
                request, _("Tag {} is not linked to an asset.").format(tag_id)
            )
            return redirect(
                reverse("admin:scantags_scantag_change", args=[scan_tag.id])
            )
    except ScanTag.DoesNotExist:
        scan_tag = ScanTag(id=tag_id)
        try:
            scan_tag.full_clean()
            scan_tag.save()
        except ValidationError as e:
            messages.error(
                request, _("Scanned a tag with an invalid id: {}").format(e.messages)
            )
            return redirect(reverse("admin:scantags_scantag_changelist"))
        else:
            messages.success(request, _("New tag generated: {}").format(tag_id))
            return redirect(
                reverse("admin:scantags_scantag_change", args=[scan_tag.id])
            )
