import io
import json
import os
import zipfile

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.cache import add_never_cache_headers, patch_cache_control
from django.utils.translation import gettext as _
from django.views import View

from inventory.models.asset import Asset
from inventory.models.attachment import Attachment
from inventory_frontend.views.mixins import StaffViewMixin


class AttachmentDeleteView(StaffViewMixin, View):
    def post(self, request, asset_pk, attachment_pk):
        asset = get_object_or_404(Asset, pk=asset_pk)
        attachment = get_object_or_404(Attachment, pk=attachment_pk, asset=asset)

        try:
            attachment.delete()
            if "quiet" not in request.GET:
                messages.success(request, _("Attachment deleted."))
        except Exception as e:
            messages.error(
                request, _("Deleting the attachment failed: %(error)s") % {"error": e}
            )

        return JsonResponse({"success": True})


class AttachmentReorderView(StaffViewMixin, View):
    def post(self, request, asset_pk):
        asset = get_object_or_404(Asset, pk=asset_pk)

        try:
            data = json.loads(request.body)
            attachment_ids = data.get("attachment_ids", [])

            attachments = Attachment.objects.filter(
                pk__in=attachment_ids, asset=asset
            ).in_bulk()
            to_update = []
            for index, attachment_id in enumerate(attachment_ids):
                attachment = attachments.get(int(attachment_id))
                if attachment is None:
                    continue
                attachment.order = index
                to_update.append(attachment)
            Attachment.objects.bulk_update(to_update, ["order"])

            return JsonResponse({"success": True})

        except Exception as e:
            messages.error(
                request,
                _("Reordering the attachments failed: %(error)s") % {"error": e},
            )
            return JsonResponse({"success": False, "error": str(e)}, status=400)


class AttachmentDownloadView(StaffViewMixin, View):
    def get(self, request, asset_pk, attachment_pk):
        asset = get_object_or_404(Asset, pk=asset_pk)
        attachment = get_object_or_404(Attachment, pk=attachment_pk, asset=asset)

        try:
            file_handle = attachment.attachment.open("rb")
            response = FileResponse(
                file_handle, as_attachment=True, filename=attachment.filename
            )
            return response
        except Exception as e:
            return JsonResponse({"success": False, "error": str(e)}, status=500)


class AttachmentThumbnailView(LoginRequiredMixin, View):
    def get(self, request, asset_pk, attachment_pk):
        attachment = get_object_or_404(Attachment, pk=attachment_pk, asset_id=asset_pk)

        if attachment.thumbnail:
            try:
                with attachment.thumbnail.open("rb") as file:
                    response = HttpResponse(file.read(), content_type="image/webp")
            except FileNotFoundError:
                pass
            else:
                patch_cache_control(
                    response, private=True, max_age=31536000, immutable=True
                )
                return response

        response = redirect(attachment.attachment.url)
        add_never_cache_headers(response)
        return response


class AttachmentDownloadZipView(StaffViewMixin, View):
    def post(self, request, asset_pk):
        asset = get_object_or_404(Asset, pk=asset_pk)

        try:
            data = json.loads(request.body)
            attachment_ids = data.get("attachment_ids", [])

            if not attachment_ids:
                return JsonResponse(
                    {"success": False, "error": "No attachments selected"}
                )

            if len(attachment_ids) == 1:
                attachment = get_object_or_404(
                    Attachment, pk=attachment_ids[0], asset=asset
                )
                file_handle = attachment.attachment.open("rb")
                response = FileResponse(
                    file_handle, as_attachment=True, filename=attachment.filename
                )
                return response

            zip_buffer = io.BytesIO()

            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
                for attachment_id in attachment_ids:
                    try:
                        attachment = Attachment.objects.get(
                            pk=attachment_id, asset=asset
                        )
                        filename = os.path.basename(attachment.attachment.name)
                        with attachment.attachment.open("rb") as f:
                            zip_file.writestr(filename, f.read())
                    except (Attachment.DoesNotExist, FileNotFoundError):
                        continue

            zip_buffer.seek(0)
            response = HttpResponse(
                zip_buffer.getvalue(), content_type="application/zip"
            )
            response["Content-Disposition"] = (
                f'attachment; filename="{asset.name}_attachments.zip"'
            )

            return response

        except Exception as e:
            return JsonResponse({"success": False, "error": str(e)})
