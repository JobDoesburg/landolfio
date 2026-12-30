from django.contrib.admin import display, register
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from accounting.models.contact import Contact
from moneybird.admin import MoneybirdResourceModelAdmin


@register(Contact)
class ContactAdmin(MoneybirdResourceModelAdmin):
    ordering = ("last_name", "first_name", "company_name", "customer_id")
    list_display = (
        "__str__",
        "_email",
        "phone",
        "address_1",
        "city",
        "has_mandate",
        "view_on_moneybird",
    )
    list_filter = ("moneybird_payments_mandate", "sepa_active")

    search_fields = (
        "company_name",
        "first_name",
        "last_name",
        "customer_id",
        "email",
        "address_1",
        "address_2",
        "zip_code",
        "city",
        "country",
        "phone",
        "email",
        "tax_number",
        "chamber_of_commerce",
        "attention",
        "send_invoices_to_attention",
        "send_invoices_to_email",
        "send_estimates_to_attention",
        "send_estimates_to_email",
        "sepa_iban",
        "sepa_iban_account_name",
        "sepa_mandate_id",
    )

    fieldsets = [
        (
            None,
            {
                "fields": (
                    "first_name",
                    "last_name",
                    "company_name",
                )
            },
        ),
        (
            _("Contact details"),
            {
                "fields": (
                    "address_1",
                    "address_2",
                    "zip_code",
                    "city",
                    "country",
                    "phone",
                    "send_invoices_to_email",
                    "send_estimates_to_email",
                    "send_invoices_to_attention",
                    "send_estimates_to_attention",
                    "email",
                    "email_ubl",
                ),
            },
        ),
        (
            _("Advanced"),
            {
                "fields": (
                    "customer_id",
                    "tax_number",
                    "tax_number_valid",
                    "chamber_of_commerce",
                    "bank_account",
                    "attention",
                ),
            },
        ),
        (
            _("SEPA"),
            {
                "fields": (
                    "moneybird_payments_mandate",
                    "sepa_active",
                    "sepa_iban",
                    "sepa_iban_account_name",
                    "sepa_bic",
                    "sepa_mandate_id",
                    "sepa_mandate_date",
                    "sepa_sequence_type",
                ),
            },
        ),
        (
            _("Moneybird"),
            {
                "fields": ("sales_invoices_url",),
            },
        ),
    ]

    @display(boolean=True, description=_("mandate"))
    def has_mandate(self, contact):
        return contact.has_mandate

    @staticmethod
    def _email(instance):
        return format_html('<a href="mailto:{0}">{0}</a>', instance.email or "")

    @staticmethod
    def _sales_invoice_url(instance):
        return format_html(
            '<a href="{0}" target="_blank">{0}</a>', instance.sales_invoices_url
        )
