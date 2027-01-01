import re
from datetime import timedelta
from urllib.parse import quote, urlencode

import segno
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from accounting.models import Contact
from inventory.models.asset import (
    ISSUED_STATES,
    STATES_WITH_LOCATION,
    Asset,
    AssetStates,
)
from inventory.models.location import Location
from inventory.models.status_change import StatusChange
from inventory.numbers import find_assets_by_number, get_asset_numbers
from inventory.services import change_status, lock_assets
from inventory_frontend.queries import with_current_status
from inventory_frontend.status_actions import ARCHIVED_STATES
from new_rental_customers.models import NewRentalCustomer

LOCATIONS_KEY = "hand_out_locations"
UNDO_PERIOD = timedelta(hours=12)
RENTED_STATES = (AssetStates.ISSUED_RENT, AssetStates.ISSUED_LOAN)


def get_open_renters(closed_since=None):
    """
    The registrations of renters that still have to be processed.

    Together with those that were closed recently, so that nothing is skipped while
    somebody scrolls through the list and processes registrations at the same time.
    """
    unprocessed = Q(closed=False)
    if closed_since:
        unprocessed |= Q(date_closed__gte=closed_since)
    return NewRentalCustomer.objects.exclude(date_due__gt=timezone.localdate()).filter(
        unprocessed
    )


def get_handed_out_assets():
    """The assets that somebody took along, without a registration of the customer."""
    registered = NewRentalCustomer.assets.through.objects.filter(
        ticket__in=NewRentalCustomer.objects.filter(closed=False).values("pk")
    )
    return (
        with_current_status(Asset.objects.all())
        .filter(effective_status=AssetStates.ISSUED_UNPROCESSED)
        .exclude(pk__in=registered.values("asset"))
    )


def get_latest_status_changes(assets):
    """The last change of the status of each of these assets."""
    changes = (
        StatusChange.objects.filter(asset__in=assets, new_status__isnull=False)
        .select_related("contact")
        .order_by("status_date", "created_at")
    )
    return {change.asset_id: change for change in changes}


def group_handed_out(assets):
    """The assets that were handed out together, because the same customer has them."""
    changes = get_latest_status_changes(assets)
    groups = {}
    for asset in assets:
        change = changes.get(asset.pk)
        key = (change.created_at, change.status_date) if change else asset.pk
        group = groups.setdefault(key, {"assets": [], "note": "", "contact": None})
        group["assets"].append(asset)
        group["note"] = group["note"] or (change.comments if change else "")
        group["contact"] = group["contact"] or (change.contact if change else None)
    for group in groups.values():
        group["query"] = urlencode([("asset", asset.pk) for asset in group["assets"]])
    return list(groups.values())


def hand_out(assets, status_date, comments="", contact=None, earlier=()):
    """
    Record that a customer took along these assets, before this is processed further.

    There is no contact if the customer is new. The customer may have taken along other
    assets earlier. All changes get the same contact, and the same time to know later
    which assets belong together.

    Returns the locations where the assets were, to be able to undo this.
    """
    locations = {}
    with transaction.atomic():
        lock_assets(assets)
        undoable = get_undoable_changes([*earlier, *assets])
        changes = list(undoable.values())
        for change in changes:
            if change.contact != contact:
                change.contact = contact
                change.save(update_fields=["contact"])
        for asset in assets:
            if asset.pk in undoable and comments:
                undoable[asset.pk].comments = comments
                undoable[asset.pk].save(update_fields=["comments"])
            if asset.pk in undoable or (
                asset.current_status == AssetStates.ISSUED_UNPROCESSED
                and not (comments or contact)
            ):
                continue
            if asset.location_id:
                locations[str(asset.pk)] = [asset.location_id, asset.location_nr]
            changes.append(
                change_status(
                    asset,
                    AssetStates.ISSUED_UNPROCESSED,
                    status_date,
                    comments=comments,
                    contact=contact,
                )
            )
        StatusChange.objects.filter(pk__in=[change.pk for change in changes]).update(
            created_at=timezone.now()
        )
    return locations


class LaterStatusError(Exception):
    """The status of an asset already changed after the chosen date."""


def apply_to_all(form, assets):
    """Change the status of all these assets, or of none of them."""
    with transaction.atomic():
        outdated = [asset.name for asset in assets if not form.apply(asset)]
        if outdated:
            raise LaterStatusError(", ".join(outdated))


def describe_outcome(assets, status, contact=None):
    """What happened to the assets, for the person who processed them."""
    texts = {
        AssetStates.ISSUED_RENT: (
            _("%(names)s is rented out to %(contact)s"),
            _("%(names)s is rented out"),
        ),
        AssetStates.ISSUED_LOAN: (
            _("%(names)s is lent out to %(contact)s"),
            _("%(names)s is lent out"),
        ),
    }
    with_contact, without_contact = texts.get(status, (_("%(names)s is back"),) * 2)
    names = ", ".join(str(asset) for asset in assets)
    return (with_contact if contact else without_contact) % {
        "names": names,
        "contact": contact,
    }


def get_undoable_changes(assets):
    """The status changes of assets that were handed out not long ago."""
    since = timezone.now() - UNDO_PERIOD
    return {
        pk: change
        for pk, change in get_latest_status_changes(assets).items()
        if change.new_status == AssetStates.ISSUED_UNPROCESSED
        and change.created_at > since
    }


def undo_hand_out(assets, locations):
    """
    Forget that these assets were handed out, and put them back where they were.

    An asset that was already handed out to somebody before that, still is.
    """
    undone = []
    with transaction.atomic():
        for pk, change in get_undoable_changes(assets).items():
            change.delete()
            asset = Asset.objects.get(pk=pk)
            location, number = locations.get(str(asset.pk), (None, None))
            if location and asset.current_status in STATES_WITH_LOCATION:
                asset.location = Location.objects.filter(pk=location).first()
                asset.location_nr = number if asset.location else None
                asset.save()
            undone.append(asset)
    return undone


def get_contact(changes):
    """The customer of these status changes, if that is somebody we already know."""
    return next((change.contact for change in changes if change.contact), None)


def make_qr_code(url):
    return segno.make(url, error="m", micro=False).svg_data_uri(border=0)


def get_registration_url(assets=(), day=None):
    """The form for the customer, in which we already filled in the instruments."""
    url = settings.BASE_URL + reverse("new_rental_customers:new-rental-customer")
    params = {}
    if assets:
        params["instruments"] = ",".join(asset.name for asset in assets)
    if day:
        params["date"] = day.isoformat()
    return f"{url}?{urlencode(params, safe=',')}" if params else url


def find_mobile_number(text):
    """A Dutch mobile phone number in a note, in the way that WhatsApp wants it."""
    digits = re.sub(r"[^\S\n]|[\-.()]", "", text or "")
    match = re.search(r"(?<!\d)(?:\+31|0031|0)0?(6\d{8})(?!\d)", digits)
    return f"31{match[1]}" if match else ""


def get_sharing_options(assets):
    """How the customer of these assets can get to the form."""
    changes = get_latest_status_changes(assets).values()
    contact = get_contact(changes)
    day = max((change.status_date for change in changes), default=None)
    url = get_registration_url(assets, day)
    names = ", ".join(str(asset) for asset in assets)
    text = _(
        "Hello! You got this from us: %(names)s. Would you fill in your details here? "
        "%(url)s Kind regards, VOF Doesburg"
    ) % {"names": names, "url": url}
    texts = [contact.phone if contact else "", *(change.comments for change in changes)]
    number = next(filter(None, map(find_mobile_number, texts)), "")
    email = quote(contact.email or "") if contact else ""
    subject = _("Your instrument from VOF Doesburg")
    return {
        "url": url,
        "qr": make_qr_code(url),
        "whatsapp": f"https://wa.me/{number}?text={quote(text, safe='')}",
        "mail": f"mailto:{email}?subject={quote(subject)}&body={quote(text, safe='')}",
    }


def describe_renters(tickets):
    """Add to each registration which assets it is about, and what to do with them."""
    tickets = list(tickets)
    numbers = get_asset_numbers()
    found = {}
    for ticket in tickets:
        assets, unknown = find_assets_by_number(ticket.instrument_numbers, numbers)
        linked = [asset.pk for asset in ticket.assets.all()]
        found[ticket.pk] = linked or [asset.pk for asset in assets]
        ticket.unknown_text = ", ".join(unknown) or (
            "" if found[ticket.pk] else ticket.instrument_numbers
        )
    assets = (
        with_current_status(Asset.objects.all())
        .select_related("category", "size")
        .defer("moneybird_data", "raw_data")
        .in_bulk({pk for pks in found.values() for pk in pks})
    )
    handed_out = [
        asset
        for asset in assets.values()
        if asset.effective_status == AssetStates.ISSUED_UNPROCESSED
    ]
    for asset in handed_out:
        asset.note = ""
    for pk, change in get_latest_status_changes(handed_out).items():
        assets[pk].note = change.comments
    contacts = Contact.objects.in_bulk(
        {asset.latest_contact_id for asset in assets.values()} - {None}
    )
    for ticket in tickets:
        ticket.received_on = (
            ticket.date_received or timezone.localtime(ticket.date_created).date()
        )
        ticket.items = [
            describe_rental(ticket, assets[pk], contacts) for pk in found[ticket.pk]
        ]
        ticket.to_rent = [item for item in ticket.items if item["kind"] == "to_rent"]
    return tickets


def describe_rental(ticket, asset, contacts):
    """What the status of an asset means for the registration of a renter."""
    status = asset.effective_status
    since = asset.status_since
    rented = status in RENTED_STATES
    holder = contacts.get(asset.latest_contact_id) if status in ISSUED_STATES else None
    if status in ARCHIVED_STATES:
        kind = "archived"
    elif rented and holder and holder.pk == ticket.contact_id:
        kind = "rented"
    elif status == AssetStates.ISSUED_UNPROCESSED or (rented and not holder):
        kind = "to_rent"
    elif since and (
        since > ticket.received_on or holder and since == ticket.received_on
    ):
        kind = "changed_later"
    else:
        kind = "to_rent"
    return {
        "asset": asset,
        "kind": kind,
        "holder": holder,
        "attention": kind in ("archived", "changed_later")
        or bool(holder and holder.pk != ticket.contact_id),
    }


def confirm_rental(ticket, chosen=(), status=AssetStates.ISSUED_RENT):
    """
    Rent or lend out the assets of a registration, and close the registration.

    The chosen assets are always included. Otherwise it only concerns the assets of
    which the status did not change after the customer received them.
    """
    if chosen:
        ticket.assets.add(*chosen)
        assets = list(chosen)
    else:
        assets = [item["asset"] for item in ticket.to_rent]
        ticket.assets.add(*(item["asset"] for item in ticket.items))
    changes = get_latest_status_changes(assets)
    for asset in assets:
        change = changes.get(asset.pk)
        if change and change.new_status == status and not change.contact_id:
            change.contact = ticket.contact
            change.save()
            continue
        change_status(
            asset,
            status,
            (
                max(ticket.received_on, change.status_date)
                if change
                else ticket.received_on
            ),
            contact=ticket.contact,
        )
    ticket.close()
    return assets
