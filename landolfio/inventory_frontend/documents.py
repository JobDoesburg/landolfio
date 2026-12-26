"""Checking and storing the invoices and receipts of purchases."""

import os

from django.core.files.base import ContentFile
from PIL import Image

from inventory.heic import heic_to_jpeg
from inventory.models.purchase import PurchaseDocument
from inventory.services import PHOTO_EXTENSIONS

MAX_DOCUMENT_SIZE = 25 * 1024 * 1024


def store_document(purchase, file):
    """Add an invoice or receipt. Raises a ValueError if it is not a PDF or a photo."""
    if file.size > MAX_DOCUMENT_SIZE:
        raise ValueError("Too large")
    name = os.path.basename(file.name)[:200]
    base = os.path.splitext(name)[0] or "document"
    is_pdf = b"%PDF-" in file.read(1024)
    file.seek(0)
    if is_pdf:
        extension = ".pdf"
    else:
        try:
            with Image.open(file) as image:
                image_format = image.format
                image.verify()
            file.seek(0)
            if image_format == "HEIF":
                file, image_format = ContentFile(heic_to_jpeg(file)), "JPEG"
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as e:
            raise ValueError("Not a PDF or photo") from e
        if image_format not in PHOTO_EXTENSIONS:
            raise ValueError("Not a supported photo")
        extension = PHOTO_EXTENSIONS[image_format]
    document = PurchaseDocument(purchase=purchase, name=f"{base}{extension}")
    document.file.save(f"{base}{extension}", file, save=False)
    document.save()
    return document
