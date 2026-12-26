import os
import re
from functools import lru_cache
from itertools import pairwise
from typing import Union

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone
from django_drf_filepond.api import store_upload
from django_drf_filepond.models import StoredUpload, TemporaryUpload
from PIL import Image

from inventory.heic import convert_heic_upload, heic_to_jpeg
from inventory.models.asset import Asset, AssetStates
from inventory.models.attachment import Attachment, attachments_directory_path
from inventory.models.status_change import StatusChange
from inventory.moneybird import MoneybirdAssetService

MIN_ASSET_NAME_LENGTH_FOR_FUZZY_LINK = 3
MAX_WORDS_IN_ASSET_NAME = 4
PHOTO_EXTENSIONS = {
    "JPEG": ".jpg",
    "MPO": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
    "GIF": ".gif",
}


@lru_cache(maxsize=None)
def get_split_regex_pattern():
    delimiters = " ", ",", ":", ";", ".", "\n", "-", "\t", "\r", "[", "]", "(", ")"
    return "|".join(map(re.escape, delimiters))


def split_description(description: str) -> list[str]:
    return re.split(get_split_regex_pattern(), description)


def find_existing_asset_from_description(description: str) -> list[Asset]:
    if not description:
        return []
    words = set(split_description(description))
    words |= {word.upper() for word in words if re.search(r"\d", word)}
    return list(Asset.objects.filter(name__in=words))


def normalize_asset_name(name: str) -> str:
    return re.sub(r"[\W_]+", "", name.replace("/", "x")).lower()


def get_asset_numbers() -> dict[str, list]:
    numbers = {}
    for pk, name in Asset.objects.order_by("name").values_list("pk", "name"):
        numbers.setdefault(normalize_asset_name(name), []).append(pk)
    return numbers


def find_assets_by_number(text: str, numbers=None) -> tuple[list[Asset], list[str]]:
    """
    Find the assets whose numbers somebody typed, whatever the case and the spaces.

    Returns the assets in the order in which they were typed, and the words that look
    like a number but do not belong to an asset. Text without numbers is ignored.
    """
    if not text or not re.search(r"\w", text):
        return [], []

    numbers = get_asset_numbers() if numbers is None else numbers
    found, unknown = [], []
    for part in re.split(r"[,;:\r\n]+", text):
        words = re.findall(r"[^\W_][\w/]*", part)
        while words:
            size = _count_words_of_number(words, numbers)
            if size:
                found += numbers[normalize_asset_name("".join(words[:size]))]
            elif re.search(r"\d", words[0]) and not re.fullmatch(r"\d/\d", words[0]):
                unknown.append(words[0])
            del words[: size or 1]

    assets = Asset.objects.select_related("category", "size").in_bulk(set(found))
    return [assets[pk] for pk in dict.fromkeys(found)], list(dict.fromkeys(unknown))


def _count_words_of_number(words, numbers):
    """How many of the first words are together the number of an asset, such as V 12."""
    for size in range(min(len(words), MAX_WORDS_IN_ASSET_NAME), 0, -1):
        number = words[:size]
        if size > 1 and (
            all(normalize_asset_name(word) in numbers for word in number)
            or any(a[-1].isdigit() and b[0].isdigit() for a, b in pairwise(number))
        ):
            continue
        if normalize_asset_name("".join(number)) in numbers:
            return size
    return 0


def find_unique_unlinked_asset_for_moneybird_name(
    moneybird_name: str, unlinked_assets=None
) -> tuple[Union[Asset, None], list[Asset]]:
    """
    Find the unique unlinked local Asset whose name appears as a whole word
    in the Moneybird name (so "V11" matches "Viool V11" but "V1" does not).
    Returns (asset_or_None, all_matches). When more than one local asset
    matches, the first element is None and the caller can inspect all_matches
    to decide what to do.
    """
    if not moneybird_name:
        return None, []

    if unlinked_assets is None:
        unlinked_assets = list(Asset.objects.filter(moneybird_asset_id__isnull=True))

    words_lower = {w.lower() for w in split_description(moneybird_name) if w}
    matches = [
        asset
        for asset in unlinked_assets
        if asset.name
        and len(asset.name.strip()) >= MIN_ASSET_NAME_LENGTH_FOR_FUZZY_LINK
        and asset.name.strip().lower() in words_lower
    ]

    if len(matches) == 1:
        return matches[0], matches
    return None, matches


def store_filepond_attachment(asset, temporary_upload):
    upload_id = temporary_upload.upload_id
    with transaction.atomic():
        asset = Asset.objects.select_for_update().get(pk=asset.pk)
        stored_upload = StoredUpload.objects.filter(upload_id=upload_id).first()
        if stored_upload is None:
            upload_name = convert_heic_upload(temporary_upload)
            try:
                with transaction.atomic():
                    stored_upload = store_upload(
                        upload_id,
                        attachments_directory_path(
                            Attachment(asset=asset), upload_name
                        ),
                    )
            except IntegrityError:
                stored_upload = StoredUpload.objects.filter(upload_id=upload_id).first()
                if stored_upload is None:
                    raise
        TemporaryUpload.objects.filter(upload_id=upload_id).delete()

        if asset.attachments.filter(attachment=stored_upload.file.name).exists():
            return None
        max_order = asset.attachments.aggregate(Max("order"))["order__max"] or 0
        attachment = Attachment(asset=asset, order=max_order + 1)
        attachment.attachment = stored_upload.file
        attachment.save()
        put_before_old_photos(attachment)
        mark_as_changed(asset)
        return attachment


def store_photo(asset, file):
    """Add an uploaded photo to an asset. Raises a ValueError if it is not a photo."""
    try:
        with Image.open(file) as image:
            image_format = image.format
            image.verify()
        file.seek(0)
        if image_format == "HEIF":
            file, image_format = ContentFile(heic_to_jpeg(file), file.name), "JPEG"
    except (AttributeError, OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError("Not a photo") from e
    if image_format not in PHOTO_EXTENSIONS:
        raise ValueError("Not a supported photo")

    name = os.path.splitext(os.path.basename(file.name))[0][:100]
    with transaction.atomic():
        asset = Asset.objects.select_for_update().get(pk=asset.pk)
        max_order = asset.attachments.aggregate(Max("order"))["order__max"] or 0
        attachment = Attachment(asset=asset, order=max_order + 1)
        attachment.attachment.save(
            f"{name}{PHOTO_EXTENSIONS[image_format]}", file, save=False
        )
        attachment.save()
        put_before_old_photos(attachment)
        mark_as_changed(asset)
    return attachment


def put_before_old_photos(attachment):
    """Put a new photo before the photos that it replaces, after the other new photos."""
    needed_since = attachment.asset.new_photos_needed_since
    if needed_since is None or not attachment.is_image:
        return
    attachments = list(attachment.asset.attachments.exclude(pk=attachment.pk))
    position = 0
    for index, other in enumerate(attachments, start=1):
        if other.is_image and other.created_at and other.created_at > needed_since:
            position = index
    attachments.insert(position, attachment)
    for order, item in enumerate(attachments):
        item.order = order
    Attachment.objects.bulk_update(attachments, ["order"])


def review_photos(asset, decision, returned_on=None):
    """
    Record what somebody decided about the photos of an asset.

    The photos are still good, new photos are needed, or not needed after all. With
    "undo" it is as if nobody has looked at the photos yet.
    """
    if decision == "good":
        today = timezone.localdate()
        asset.photos_checked_on = max(returned_on or today, today)
        asset.new_photos_needed_since = None
    elif decision == "new":
        asset.new_photos_needed_since = timezone.now()
    elif decision == "not_needed":
        asset.new_photos_needed_since = None
    elif decision == "undo":
        asset.photos_checked_on = None
        asset.new_photos_needed_since = None
    else:
        raise ValueError("Unknown decision")
    Asset.objects.filter(pk=asset.pk).update(
        photos_checked_on=asset.photos_checked_on,
        new_photos_needed_since=asset.new_photos_needed_since,
    )


def mark_as_changed(asset):
    Asset.objects.filter(pk=asset.pk).update(updated_at=timezone.now())


def change_status(
    asset,
    new_status,
    status_date,
    comments="",
    contact=None,
    location=None,
    location_nr=None,
):
    """
    Record a status change, optionally putting the asset in a new location.

    The location is only changed if the new status is now the current status, which is
    not the case if there is a status change with a later date.
    """
    with transaction.atomic():
        status_change = StatusChange.objects.create(
            asset=asset,
            new_status=new_status or None,
            status_date=status_date,
            comments=comments,
            contact=contact,
        )
        if new_status and asset.current_status != new_status:
            return status_change
        if location is not None and location != asset.location:
            asset.location = location
            asset.location_nr = location_nr
            asset.save()
        elif location_nr is not None and asset.location is not None:
            asset.location_nr = location_nr
            asset.save()
    return status_change


def sync_disposal_to_moneybird(asset, status, status_date, comments=""):
    """Dispose the asset on Moneybird, because it was sold or amortized."""
    service = MoneybirdAssetService()
    date = status_date.strftime("%Y-%m-%d")
    if status == AssetStates.SOLD:
        description = f"Verkocht - {comments}" if comments else "Verkocht"
        service.create_divestment_value_change(
            asset.moneybird_asset_id, date, description
        )
    elif status == AssetStates.AMORTIZED:
        description = f"Afgeschreven - {comments}" if comments else "Afgeschreven"
        service.fully_depreciate_asset(asset.moneybird_asset_id, date, description)
