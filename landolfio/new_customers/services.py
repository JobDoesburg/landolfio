import hashlib
import re
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override

from accounting.models import Contact
from new_customers.models import NewCustomer
from website.email import send_email

ADDRESS_FIELDS = ("address_1", "address_2", "zip_code", "city", "country")
MAX_CONFIRMATIONS_PER_DAY = 3


def get_registration_key(form, contact_form):
    """The same key for the same details on the same day, to not register them twice."""
    details = sorted((contact_form.cleaned_data | form.cleaned_data).items())
    text = f"{timezone.localdate()} {type(form).__name__} {details}"
    return hashlib.sha256(text.encode()).hexdigest()


def send_new_customer_notification(obj):
    """Email the admin when a new customer registers."""
    with override(settings.LANGUAGE_CODE):
        send_email(
            to=settings.NOTIFICATION_EMAIL,
            subject=_("New customer registration: {}").format(obj.contact),
            txt_template="email/new-customer.txt",
            html_template="email/new-customer.html",
            context={
                "obj": obj,
                "count": NewCustomer.objects.filter(closed=False).count(),
            },
        )


def send_registration_confirmation(obj, details, mandate_url=None):
    """
    Email the customer what we received, with the link to approve the direct debit.

    Anybody can fill in the form with the address of somebody else, so the number of
    emails to the same address is limited. Returns whether the email was sent.
    """
    recent = NewCustomer.objects.filter(
        contact__email__iexact=details["email"],
        date_created__gte=timezone.now() - timedelta(days=1),
    )
    if recent.count() > MAX_CONFIRMATIONS_PER_DAY:
        return False

    send_email(
        to=details["email"],
        subject=_("Your registration at VOF Doesburg"),
        txt_template="email/registration-confirmation.txt",
        html_template="email/registration-confirmation.html",
        context={
            "obj": obj,
            "details": details,
            "assets": obj.assets.select_related("category", "size"),
            "mandate_url": mandate_url,
        },
    )
    if mandate_url:
        mark_mandate_as_sent(obj)
    return True


def send_sepa_mandate_request(obj):
    """Email the customer a new link to approve the direct debit."""
    with override(obj.language or settings.LANGUAGE_CODE):
        send_email(
            to=obj.contact.email,
            subject=_("Direct debit at VOF Doesburg"),
            txt_template="email/mandate-request.txt",
            html_template="email/mandate-request.html",
            context={
                "contact": obj.contact,
                "mandate_url": obj.contact.get_payments_mandate_url(),
            },
        )
    mark_mandate_as_sent(obj)


def mark_mandate_as_sent(obj):
    obj.sepa_mandate_sent = True
    NewCustomer.objects.filter(pk=obj.pk).update(sepa_mandate_sent=True)


def detect_duplicate_contact(contact: Contact):
    """Detect duplicate contacts."""
    all_contacts = Contact.objects.all()

    if contact.id:
        all_contacts = all_contacts.exclude(id=contact.id)

    return (
        all_contacts.filter(
            email__iexact=contact.email,
            first_name__iexact=contact.first_name,
            last_name__iexact=contact.last_name,
        )
        .order_by("pk")
        .first()
    )


def normalize_detail(field, value):
    """The part of a contact detail that matters, to see whether it really changed."""
    value = str(value or "")
    if field == "phone":
        return re.sub(r"^(00)?31", "0", re.sub(r"\D", "", value.replace("(0)", "")))
    if field == "zip_code":
        return re.sub(r"\s", "", value).lower()
    return " ".join(value.split()).lower()


def get_changed_details(contact, details):
    """The details that differ from what we already know about a contact."""

    def is_changed(field):
        return normalize_detail(field, details[field]) != normalize_detail(
            field, getattr(contact, field)
        )

    changed = [field for field in details if details[field] and is_changed(field)]
    if "address_1" in changed and is_changed("address_2"):
        changed.append("address_2")
    return {field: str(details[field] or "") for field in dict.fromkeys(changed)}
