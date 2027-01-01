"""Searching for assets by what somebody typed: what matches, in which order and why."""

import re
from itertools import chain

from django.db.models import (
    Case,
    IntegerField,
    Q,
    Value,
    When,
    prefetch_related_objects,
)
from django.db.models.functions import Coalesce, Length, Replace, Upper
from django.utils.translation import gettext as _

from accounting.models.contact import Contact
from inventory.models.asset import ISSUED_STATES, Asset
from inventory.models.asset_on_document_line import AssetSubscription
from inventory.models.asset_property import AssetPropertyValue
from inventory.models.category import Category, Size
from inventory.models.remarks import Remark
from inventory.models.status_change import StatusChange
from tickets.models import Ticket

PUBLIC_FIELDS = ("name", "category__name", "category__name_singular", "size__name")
INTERNAL_FIELDS = ("location__name", "owner_name", "description")
CONTACT_FIELDS = ("first_name", "last_name", "company_name")
CONTACT_OF_RELATED_FIELDS = tuple(f"contact__{field}" for field in CONTACT_FIELDS)
CONTACT_OF_SUBSCRIPTION_FIELDS = tuple(
    f"subscription__contact__{field}" for field in CONTACT_FIELDS
)
SNIPPET_LENGTH = 60
PHONE_PATTERN = re.compile(r"\+?\d(?:[\s\-./()]*\d){2,}")
PHONE_SEPARATORS = (" ", "-", ".", "/", "(", ")", "+")


def _contains(fields, word):
    condition = Q()
    for field in fields:
        condition |= Q(**{f"{field}__icontains": word})
    return condition


def _rank(*conditions):
    """A number for sorting: the position of the first condition that holds."""
    return Case(
        *[When(condition, then=Value(i)) for i, condition in enumerate(conditions)],
        default=Value(len(conditions)),
        output_field=IntegerField(),
    )


def join_number(query):
    """The query as one number, because C 12 and C-12 are also ways to type C12."""
    return re.sub(r"[\s-]+", "", query) or query


def search_assets(query, public=False):
    """Find assets for which every word of the query matches somewhere."""
    fields = PUBLIC_FIELDS
    related = [(AssetPropertyValue, "asset", ("value",))]
    if not public:
        fields += INTERNAL_FIELDS
        related += [
            (Remark, "asset", ("remark",)),
            (StatusChange, "asset", ("comments", *CONTACT_OF_RELATED_FIELDS)),
            (Ticket, "assets", ("description", *CONTACT_OF_RELATED_FIELDS)),
            (AssetSubscription, "asset", CONTACT_OF_SUBSCRIPTION_FIELDS),
        ]
    every_word = Q()
    for word in query.split():
        condition = _contains(fields, word)
        for model, asset_field, related_fields in related:
            matches = model.objects.filter(
                _contains(related_fields, word), **{f"{asset_field}__isnull": False}
            )
            condition |= Q(pk__in=matches.order_by().values(asset_field))
        every_word &= condition
    return Asset.objects.filter(every_word | Q(name__icontains=join_number(query)))


def _has_phone_number(text):
    """
    Contacts with this part of a phone number, however it was typed.

    So 06 12 and +31 6 12 both find 06-12345678 and 0031 (0)6 12345678.
    """
    digits = re.sub(r"\D", "", text)
    country_code = r"0031|31|0" if text.startswith("+") else r"0031|31(?=0?6)|0"
    if prefix := re.match(rf"({country_code})0?", digits):
        return Q(phone_digits__regex=rf"^(0031|31|0)?0?{digits[prefix.end():]}")
    return Q(phone_digits__contains=digits)


def find_contacts(query):
    """Find contacts for which every word of the query is in a name or phone number."""
    phone_digits = Coalesce("phone", Value(""))
    for separator in PHONE_SEPARATORS:
        phone_digits = Replace(phone_digits, Value(separator), Value(""))
    contacts = Contact.objects.alias(phone_digits=phone_digits)
    if phone := PHONE_PATTERN.search(query):
        in_name = Q()
        for word in phone[0].split():
            in_name &= _contains(CONTACT_FIELDS, word)
        contacts = contacts.filter(_has_phone_number(phone[0]) | in_name)
        query = query.replace(phone[0], " ")
    for word in query.split():
        contacts = contacts.filter(_contains(CONTACT_FIELDS, word))
    return contacts


def _get_customer_words(query):
    """The words that can be the name of a customer, so not cello or 3/4."""
    names = Category.objects.values_list("name", "name_singular")
    sizes = Size.objects.values_list("name", flat=True)
    known = {name.lower() for name in (*chain.from_iterable(names), *sizes)}
    return [word for word in query.split() if word.lower() not in known]


def order_by_best_match(query, archived_statuses, public=False):
    """
    First the number that was typed, then the numbers that start with it.

    After that the assets that a customer with this name has now, and those that the
    customer had before. This needs assets with their holder.
    """

    def name_matches(lookup):
        condition = Q()
        for text in {query, join_number(query)}:
            condition |= Q(**{f"name__{lookup}": text})
        return condition

    order = [_rank(*map(name_matches, ("iexact", "istartswith", "icontains")))]
    customer_words = [] if public else _get_customer_words(query)
    if customer_words:
        contacts = Contact.objects.order_by()
        for word in customer_words:
            contacts = contacts.filter(_contains(CONTACT_FIELDS, word))
        contacts = contacts.values("pk")
        changes = StatusChange.objects.filter(contact__in=contacts)
        subscriptions = AssetSubscription.objects.filter(
            subscription__contact__in=contacts
        )
        has_now = Q(holder_id__in=contacts)
        had_before = Q(pk__in=changes.order_by().values("asset"))
        had_before |= Q(pk__in=subscriptions.values("asset"))
        order.append(_rank(has_now, had_before))
    return [
        *order,
        _rank(~Q(effective_status__in=archived_statuses)),
        Case(
            When(name_matches("icontains"), then=Length("name")),
            default=Value(0),
            output_field=IntegerField(),
        ),
        Case(When(name_matches("icontains"), then=Upper("name")), default=Value("")),
        "-created_at",
        "name",
    ]


def _snippet(text, words):
    """The part of a long text around the first word that matches."""
    text = " ".join(text.split())
    positions = [text.lower().find(word) for word in words]
    start = min((position for position in positions if position >= 0), default=0)
    start = max(0, start - SNIPPET_LENGTH // 3)
    end = start + SNIPPET_LENGTH
    before = "…" if start else ""
    after = "…" if end < len(text) else ""
    return f"{before}{text[start:end].strip()}{after}"


def _get_match_texts(asset):
    """Yield everything internal that can match: an icon, a label and the text."""
    holder, others = _split_contacts(asset)
    if holder:
        yield "fa-user", "", _contact_text(holder)
    if asset.location:
        yield "fa-location-dot", "", str(asset.location)
    if asset.owner_name:
        yield "fa-user", _("Owner"), asset.owner_name
    for contact, icon, label in others:
        yield icon, label, _contact_text(contact)
    tickets = asset.tickets.all()
    for ticket in tickets:
        if ticket.contact:
            yield "fa-ticket", "", _contact_text(ticket.contact)
    for item in asset.property_values.all():
        yield "fa-tag", item.property.name, item.value
    comments = [
        asset.description,
        *(remark.remark for remark in asset.remarks.all()),
        *(change.comments for change in asset.status_changes.all()),
    ]
    for comment in comments:
        yield "fa-comment", "", comment or ""
    for ticket in tickets:
        yield "fa-ticket", "", ticket.description or ""


def _split_contacts(asset):
    """The customer who has the asset now, and the others with an icon and a label."""
    renters = [link.subscription.contact for link in asset.asset_subscriptions.all()]
    changes = reversed(asset.status_changes.all())
    contacts = [c for c in [change.contact for change in changes] + renters if c]
    is_unsure = asset.current_status in ISSUED_STATES and not asset.holder_id
    subscription = ("fa-file-contract", _("Subscription"))
    earlier = ("fa-clock-rotate-left", _("Previously"))
    holder = next((c for c in contacts if c.pk == asset.holder_id), None)
    others = [
        (contact, *(subscription if is_unsure and contact in renters else earlier))
        for contact in contacts
        if contact.pk != asset.holder_id
    ]
    return holder, others


def _contact_text(contact):
    person = f"{contact.first_name or ''} {contact.last_name or ''}".strip()
    return ", ".join(filter(None, [contact.company_name, person]))


def explain_matches(assets, query):
    """
    Why assets were found, by primary key, if you cannot see that in their number,
    category or size. This needs assets with their holder.
    """
    unseen_words = {}
    for asset in assets:
        category = asset.category
        visible = " ".join(
            [
                asset.name,
                category.name if category else "",
                category.name_singular if category else "",
                str(asset.size or ""),
            ]
        ).lower()
        words = [word for word in query.lower().split() if word not in visible]
        if words and join_number(query).lower() not in asset.name.lower():
            unseen_words[asset] = words

    prefetch_related_objects(
        list(unseen_words),
        "location",
        "status_changes__contact",
        "asset_subscriptions__subscription__contact",
        "tickets__contact",
        "property_values__property",
        "remarks",
    )
    reasons = {}
    for asset, words in unseen_words.items():
        best = 0
        for icon, label, text in _get_match_texts(asset):
            count = sum(word in text.lower() for word in words)
            if count > best:
                best = count
                snippet = _snippet(text, words)
                reasons[asset.pk] = {
                    "icon": icon,
                    "text": f"{label}: {snippet}" if label else snippet,
                }
    return reasons
