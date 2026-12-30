import os
import re
from functools import lru_cache
from typing import Union

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext as _
from django_drf_filepond.api import store_upload
from django_drf_filepond.models import StoredUpload, TemporaryUpload
from PIL import Image

from inventory.heic import HEIC_EXTENSIONS, convert_heic_upload, heic_to_jpeg
from inventory.models.asset import Asset
from inventory.models.asset_property import AssetPropertyValue
from inventory.models.attachment import Attachment, attachments_directory_path
from inventory.models.purchase import AssetPeriod
from inventory.models.status_change import StatusChange
from inventory.numbers import shorten_registration

MIN_ASSET_NAME_LENGTH_FOR_FUZZY_LINK = 3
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
    words = set(split_description(shorten_registration(description)))
    words |= {word.upper() for word in words if re.search(r"\d", word)}
    return list(Asset.objects.filter(name__in=words))


def find_unique_unlinked_asset_for_moneybird_name(
    moneybird_name: str, unlinked_assets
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
        put_in_order(attachment)
        mark_as_changed(asset)
        return attachment


def read_photo(file):
    """The photo and its extension. Raises a ValueError if it is not a photo."""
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
    return file, PHOTO_EXTENSIONS[image_format]


def store_file(asset, file, upload_id=None):
    """
    Store a photo or another file, for an attachment that still has to be saved.

    This takes the most time, so it is done before anything has to wait for it. Raises
    a ValueError for a photo that cannot be read.
    """
    name, extension = os.path.splitext(os.path.basename(file.name))
    try:
        file, extension = read_photo(file)
    except ValueError:
        if extension.lower() in (*PHOTO_EXTENSIONS.values(), ".jpeg", *HEIC_EXTENSIONS):
            raise
        file.seek(0)
    attachment = Attachment(asset=asset, upload_id=upload_id)
    attachment.attachment.save(f"{name[:100]}{extension}", file, save=False)
    return attachment


def add_attachment(attachment):
    """Add a stored file to its asset, unless the same file was added before."""
    with transaction.atomic():
        asset = Asset.objects.select_for_update().get(pk=attachment.asset_id)
        if attachment.upload_id:
            earlier = Attachment.objects.filter(upload_id=attachment.upload_id).first()
            if earlier:
                attachment.attachment.delete(save=False)
                return earlier
        max_order = asset.attachments.aggregate(Max("order"))["order__max"] or 0
        attachment.order = max_order + 1
        attachment.save()
        put_in_order(attachment)
        mark_as_changed(asset)
    return attachment


def set_property_value(asset, prop, value):
    """Save the value of a property, or remove it if the value is empty."""
    current = AssetPropertyValue.objects.filter(asset=asset, property=prop).first()
    if not value:
        if current:
            current.delete()
        return
    if current is None:
        current = AssetPropertyValue(asset=asset, property=prop)
    elif current.value == value:
        return
    current.value = value
    current.save()


def link_to_moneybird(asset, moneybird_id):
    """
    Link an asset to one that already exists on Moneybird, and take over its details.

    Returns whether the details could be retrieved. Raises a ValueError if it cannot be
    linked.
    """
    moneybird_id = moneybird_id.strip()
    if not (moneybird_id.isdecimal() and len(moneybird_id) < 19):
        raise ValueError(_("Enter a valid Moneybird asset ID."))
    linked_asset = Asset.objects.filter(moneybird_asset_id=moneybird_id).first()
    if linked_asset:
        raise ValueError(
            _("Moneybird asset %(id)s is already linked to %(name)s.")
            % {"id": moneybird_id, "name": linked_asset.name}
        )
    period = AssetPeriod.objects.filter(moneybird_asset_id=moneybird_id).first()
    if period:
        raise ValueError(
            _(
                "Moneybird asset %(id)s belongs to %(name)s from before it was bought back."
            )
            % {"id": moneybird_id, "name": period.asset.name}
        )
    asset.moneybird_asset_id = int(moneybird_id)
    asset.moneybird_unlinked_id = None
    asset.save(update_fields=["moneybird_asset_id", "moneybird_unlinked_id"])
    refreshed = asset.refresh_from_moneybird() is not None
    if not asset.moneybird_asset_id:
        raise ValueError(
            _("Moneybird asset %(id)s does not exist.") % {"id": moneybird_id}
        )
    return refreshed


def put_in_order(attachment):
    """
    Put a new file after the ones that were added earlier.

    Files are sent at the same time, so a later one can arrive first. New photos come
    before the photos that they replace.
    """
    attachments = list(attachment.asset.attachments.exclude(pk=attachment.pk))
    position = len(attachments)
    needed_since = attachment.asset.new_photos_needed_since
    if needed_since is not None and attachment.is_image:
        position = 0
        for index, other in enumerate(attachments, start=1):
            if other.is_image and other.created_at and other.created_at > needed_since:
                position = index
    while position and attachment.is_added_before(attachments[position - 1]):
        position -= 1
    if position == len(attachments):
        return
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


def lock_assets(assets):
    """Let others wait with these assets until the current transaction is done."""
    pks = [asset.pk for asset in assets]
    list(
        Asset.objects.select_for_update()
        .filter(pk__in=pks)
        .order_by("pk")
        .values_list("pk")
    )


def get_date_that_counts(asset, date):
    """This date, or that of the current status if it is later, to replace that one."""
    latest = asset.status_changes.filter(new_status__isnull=False).aggregate(
        date=Max("status_date")
    )["date"]
    return max(date, latest) if latest else date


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
