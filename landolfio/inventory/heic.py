import logging
import os
from io import BytesIO

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

logger = logging.getLogger(__name__)

HEIC_EXTENSIONS = (".heic", ".heif")
JPEG_QUALITY = 90

register_heif_opener()


def heic_to_jpeg(file) -> bytes:
    with Image.open(file) as image:
        icc_profile = image.info.get("icc_profile")
        image = ImageOps.exif_transpose(image)
        output = BytesIO()
        image.convert("RGB").save(
            output,
            "JPEG",
            quality=JPEG_QUALITY,
            exif=image.getexif(),
            icc_profile=icc_profile,
        )
    return output.getvalue()


def convert_heic_upload(temporary_upload) -> str:
    name, extension = os.path.splitext(temporary_upload.upload_name)
    if extension.lower() not in HEIC_EXTENSIONS:
        return temporary_upload.upload_name

    path = temporary_upload.get_file_path()
    try:
        content = heic_to_jpeg(path)
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        logger.warning("Could not convert %s: %s", temporary_upload.upload_id, e)
        return temporary_upload.upload_name

    with open(path, "wb") as file:
        file.write(content)
    return f"{name}.jpg"
