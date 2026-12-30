"""Of which models the changes are logged, and what is left out."""

from auditlog.registry import auditlog
from django.apps import apps

EXCLUDED_FIELDS = {
    "id",
    "created_at",
    "updated_at",
    "date_created",
    "date_updated",
    "form_id",
    "ticket_ptr",
    "newcustomer_ptr",
    "raw_data",
    "moneybird_data",
    "moneybird_state",
    "moneybird_version",
    "_synced_with_moneybird",
    "_delete_from_moneybird",
}

MODELS = {
    "inventory.Asset": {},
    "inventory.AssetPeriod": {},
    "inventory.AssetProperty": {"m2m": ["categories"]},
    "inventory.AssetPropertyValue": {},
    "inventory.Attachment": {"exclude": {"thumbnail", "upload_id", "order"}},
    "inventory.Category": {},
    "inventory.Collection": {},
    "inventory.Location": {},
    "inventory.Purchase": {},
    "inventory.PurchaseDocument": {},
    "inventory.PurchaseItem": {},
    "inventory.Remark": {},
    "inventory.Sale": {},
    "inventory.SaleItem": {},
    "inventory.Size": {"m2m": ["categories"]},
    "inventory.StatusChange": {},
    "inventory.StatusType": {},
    "accounting.Contact": {
        "exclude": {"sales_invoices_url"},
        "mask": ["bank_account", "sepa_iban"],
    },
    "scantags.ScanTag": {},
    "tickets.Ticket": {"m2m": ["assets"]},
    "tickets.TicketType": {},
    "new_customers.NewCustomer": {},
    "new_rental_customers.NewRentalCustomer": {},
}


def get_asset_data(instance):
    """To find the changes of what belongs to an asset, also after it is deleted."""
    return {"asset": str(instance.asset_id)} if instance.asset_id else None


def register_models():
    for label, options in MODELS.items():
        model = apps.get_model(label)
        excluded = EXCLUDED_FIELDS | options.get("exclude", set())
        fields = [f.name for f in model._meta.fields if f.name not in excluded]
        if "asset" in fields:
            model.get_additional_data = get_asset_data
        auditlog.register(
            model,
            include_fields=fields,
            mask_fields=options.get("mask"),
            m2m_fields=options.get("m2m"),
        )
