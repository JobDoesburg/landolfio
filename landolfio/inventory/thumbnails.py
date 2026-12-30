import logging
import os
from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

from inventory.models.attachment import Attachment

logger = logging.getLogger(__name__)

THUMBNAIL_SIZE = (600, 600)
THUMBNAIL_QUALITY = 75


def thumbnail_path(attachment: Attachment) -> str:
    filename = os.path.basename(attachment.attachment.name)
    return f"inventory/thumbnails/{attachment.asset_id}/{filename}.webp"


def render_thumbnail(file, size=THUMBNAIL_SIZE) -> bytes:
    with Image.open(file) as image:
        image.thumbnail(size)
        image = ImageOps.exif_transpose(image)
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "transparency" in image.info else "RGB")
        output = BytesIO()
        image.save(output, "WEBP", quality=THUMBNAIL_QUALITY)
    return output.getvalue()


def create_thumbnail(attachment: Attachment) -> bool:
    if not attachment.is_image:
        return False

    original = attachment.attachment.name
    storage = attachment.thumbnail.storage
    name = thumbnail_path(attachment)

    if not storage.exists(name):
        try:
            with attachment.attachment.storage.open(original, "rb") as file:
                content = render_thumbnail(BytesIO(file.read()))
        except (OSError, ValueError, Image.DecompressionBombError) as e:
            logger.warning(
                "Could not create thumbnail for attachment %s: %s", attachment.pk, e
            )
            return False
        name = storage.save(name, ContentFile(content), max_length=300)

    updated = Attachment.objects.filter(pk=attachment.pk, attachment=original).update(
        thumbnail=name
    )
    if not updated:
        storage.delete(name)
        return False
    attachment.thumbnail = name
    return True
