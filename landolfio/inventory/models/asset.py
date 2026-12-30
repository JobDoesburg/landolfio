import logging
import uuid
from contextlib import contextmanager
from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import PROTECT, Count
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from queryable_properties.managers import QueryablePropertiesManager
from queryable_properties.properties import (
    AggregateProperty,
    RelatedExistenceCheckProperty,
)

from inventory.models.category import Category, Size
from inventory.models.collection import Collection
from inventory.models.location import Location
from inventory.moneybird import MoneybirdAssetService
from moneybird.administration import Administration, MoneybirdNotConfiguredError

logger = logging.getLogger(__name__)


class FilteredRelatedExistenceCheckProperty(RelatedExistenceCheckProperty):
    def __init__(self, check_property, filter=None, *args, **kwargs):
        super().__init__(check_property, *args, **kwargs)
        self.filter = filter

    def get_queryset(self, model):
        return super().get_queryset(model).filter(self.filter)


class AssetStates(models.TextChoices):
    UNKNOWN = "unknown", _("unknown")
    PLACEHOLDER = "placeholder", _("placeholder")
    TO_BE_DELIVERED = "to_be_delivered", _("to be delivered")
    UNDER_REVIEW = "under_review", _("under review")
    MAINTENANCE_IN_HOUSE = "maintenance_in_house", _("maintenance in house")
    MAINTENANCE_EXTERNAL = "maintenance_external", _("maintenance external")
    AVAILABLE = "available", _("available")
    ISSUED_UNPROCESSED = "issued_unprocessed", _("issued unprocessed")
    ISSUED_RENT = "issued_rent", _("issued rent")
    ISSUED_LOAN = "issued_loan", _("issued loan")
    AMORTIZED = "amortized", _("amortized")
    SOLD = "sold", _("sold")


STATES_WITH_LOCATION = (
    AssetStates.AVAILABLE,
    AssetStates.UNDER_REVIEW,
    AssetStates.MAINTENANCE_IN_HOUSE,
)

REPAIR_STATES = (
    AssetStates.MAINTENANCE_IN_HOUSE,
    AssetStates.MAINTENANCE_EXTERNAL,
)

ISSUED_STATES = (
    AssetStates.ISSUED_UNPROCESSED,
    AssetStates.ISSUED_RENT,
    AssetStates.ISSUED_LOAN,
)


class AccountingStates(models.TextChoices):
    UNKNOWN = "unknown", _("unknown")  # does not occur in the accounting system
    AVAILABLE = "available", _("available")  # purchased, not amortized, not sold
    AVAILABLE_OR_AMORTIZED = "available_or_amortized", _(
        "available or amortized"
    )  # amortized at purchase
    ISSUED_RENT = "issued_rent", _("issued rent")
    ISSUED_LOAN = "issued_loan", _("issued loan")
    AMORTIZED = "amortized", _("amortized")
    SOLD = "sold", _("sold")


def validate_uppercase(value):
    if not value.isupper():
        raise ValidationError(_("Name must be uppercase"))


class DisposalReasons(models.TextChoices):
    OUT_OF_USE = "out_of_use", _("out of use")
    DIVESTED = "divested", _("divested")


DISPOSAL_BY_STATUS = {
    AssetStates.SOLD: DisposalReasons.DIVESTED,
    AssetStates.AMORTIZED: DisposalReasons.OUT_OF_USE,
}
DISPOSAL_BY_MONEYBIRD_REASON = {
    "sold": DisposalReasons.DIVESTED,
    "divested": DisposalReasons.DIVESTED,
    "out_of_use": DisposalReasons.OUT_OF_USE,
}
BOOTSTRAP_COLORS = {
    "black": "dark",
    "green": "success",
    "yellow": "warning",
    "blue": "primary",
    "red": "danger",
    "grey": "secondary",
    "gray": "secondary",
}


def get_disposal_reason(moneybird_data):
    """Why an asset is no longer active on Moneybird, or None if it still is."""
    disposal = moneybird_data.get("disposal")
    if not disposal:
        return None
    return DISPOSAL_BY_MONEYBIRD_REASON.get(
        disposal.get("reason"), DisposalReasons.OUT_OF_USE
    )


class Asset(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("created at"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("updated at"))
    id = models.UUIDField(
        primary_key=True, editable=False, default=uuid.uuid4, verbose_name=_("id")
    )
    name = models.CharField(
        verbose_name=_("name"),
        null=False,
        blank=False,
        max_length=255,
        unique=True,
        # validators=[validate_slug, validate_uppercase],
    )
    category = models.ForeignKey(
        Category,
        null=True,
        blank=False,
        on_delete=PROTECT,
        verbose_name=_("category"),
    )
    size = models.ForeignKey(
        Size, null=True, blank=True, on_delete=PROTECT, verbose_name=_("size")
    )
    location = models.ForeignKey(
        Location,
        null=True,
        blank=True,
        on_delete=PROTECT,
        verbose_name=_("location"),
    )
    location_nr = models.PositiveSmallIntegerField(
        verbose_name=_("location nr"), null=True, blank=True
    )
    collection = models.ForeignKey(
        Collection, on_delete=models.CASCADE, verbose_name=_("collection")
    )

    description = models.CharField(
        verbose_name=_("description"),
        max_length=255,
        blank=True,
        help_text=_("For example the brand, or the number that the owner uses"),
    )
    owner_name = models.CharField(
        verbose_name=_("owner"),
        max_length=255,
        blank=True,
        help_text=_("Of whom the instrument is, if it is not ours"),
    )

    listing_price = models.DecimalField(
        verbose_name=_("listing price"),
        null=True,
        blank=True,
        max_digits=10,
        decimal_places=2,
    )
    # DEPRECATED: Use current_status property which gets status from StatusChange model
    # This field is kept for backwards compatibility and as fallback when no StatusChanges exist
    local_status = models.CharField(
        max_length=40,
        choices=AssetStates.choices,
        verbose_name=_("local status"),
        default=AssetStates.UNKNOWN,
    )

    raw_data = models.JSONField(verbose_name=_("raw data"), null=True, blank=True)

    moneybird_asset_id = models.BigIntegerField(
        verbose_name=_("Moneybird asset ID"),
        null=True,
        blank=True,
        unique=True,
        help_text=_("ID of the corresponding asset in Moneybird"),
    )
    moneybird_unlinked_id = models.BigIntegerField(
        verbose_name=_("unlinked Moneybird asset ID"),
        null=True,
        blank=True,
        help_text=_("This asset in Moneybird is not linked again automatically"),
    )
    moneybird_data = models.JSONField(
        verbose_name=_("Moneybird data"),
        null=True,
        blank=True,
        help_text=_("Cached data from Moneybird API"),
    )
    start_date = models.DateField(
        verbose_name=_("start date"),
        null=True,
        blank=True,
        help_text=_("Date when the asset was put into service"),
    )
    is_margin_asset = models.BooleanField(
        verbose_name=_("is margin"),
        default=False,
        help_text=_(
            "From a tax perspective, is this property a used good to which the margin scheme applies (purchased from a consumer or purchased under the margin scheme)?"
        ),
    )
    purchase_value_asset = models.DecimalField(
        verbose_name=_("purchase value"),
        null=True,
        blank=True,
        max_digits=10,
        decimal_places=2,
        help_text=_("Purchase value of the asset"),
    )
    disposal = models.CharField(
        max_length=20,
        choices=DisposalReasons.choices,
        blank=True,
        null=True,
        verbose_name=_("disposal status"),
        help_text=_("Asset disposal reason from Moneybird data"),
    )
    current_value = models.DecimalField(
        verbose_name=_("current value"),
        null=True,
        blank=True,
        max_digits=10,
        decimal_places=2,
        help_text=_("Current value of the asset from Moneybird"),
    )

    photos_checked_on = models.DateField(
        verbose_name=_("photos checked on"),
        null=True,
        blank=True,
        help_text=_("When somebody last saw that the photos are still good"),
    )
    new_photos_needed_since = models.DateTimeField(
        verbose_name=_("new photos needed since"),
        null=True,
        blank=True,
        help_text=_("Photos added after this moment replace the older photos"),
    )

    attachment_count = AggregateProperty(Count("attachments"))

    @property
    def photos(self):
        """The attachments that are images, using prefetched attachments if possible."""
        return [a for a in self.attachments.all() if a.is_image]

    @property
    def latest_subscription(self):
        """The subscription on Moneybird that started last, whatever the status is."""
        link = (
            self.asset_subscriptions.select_related("subscription__contact")
            .order_by("-subscription__start_date", "-pk")
            .first()
        )
        return link and link.subscription

    @property
    def current_status(self):
        """Get the current status from the latest StatusChange with a non-null new_status."""
        if not hasattr(self, "_current_status_cache") and hasattr(
            self, "latest_status_from_changes"
        ):
            self._current_status_cache = (
                self.latest_status_from_changes or self.local_status
            )
        if not hasattr(self, "_current_status_cache"):
            latest_change = (
                self.status_changes.filter(new_status__isnull=False)
                .order_by("-status_date", "-created_at")
                .first()
            )
            self._current_status_cache = (
                latest_change.new_status if latest_change else self.local_status
            )
        return self._current_status_cache

    @property
    def current_status_display(self):
        """Get the display name for the current status."""
        for choice_value, choice_display in AssetStates.choices:
            if choice_value == self.current_status:
                return choice_display
        return self.current_status

    @property
    def is_disposed(self):
        """Boolean property to check if asset has been disposed/amortized."""
        return bool(self.disposal)

    @property
    def disposal_reason_display(self):
        """Get human-readable disposal reason."""
        return self.get_disposal_display() if self.disposal else None

    @property
    def sources_count(self):
        """Get the number of source documents linked to this asset in Moneybird."""
        return len((self.moneybird_data or {}).get("sources") or [])

    def _get_status_type(self, slug):
        if hasattr(self, "_status_types_by_slug"):
            return self._status_types_by_slug.get(slug)
        from inventory.models.status_type import StatusType

        return StatusType.objects.filter(slug=slug).first()

    @property
    def financial_status(self):
        """The name and the color of what the asset is on Moneybird."""
        if self.disposal:
            status_type = self._get_status_type(self.disposal)
            if status_type:
                return status_type.name, status_type.background_color
            is_out_of_use = self.disposal == DisposalReasons.OUT_OF_USE
            return self.get_disposal_display(), "dark" if is_out_of_use else "secondary"
        if self.current_value:
            return _("active"), "success"
        return _("active depreciated"), "success"

    @property
    def financial_status_display(self):
        """The financial status, with icons for what is not right about it."""
        icons = []
        if not self.sources_count:
            icons.append(("fa-link-slash", _("No source documents on Moneybird")))
        if self.has_status_warning:
            title = _("Does not match the status in the inventory")
            icons.append(("fa-triangle-exclamation", title))
        return format_html(
            "{}{}",
            self.financial_status[0],
            format_html_join(
                "", ' <i class="fa-solid {} fa-xs" title="{}"></i>', icons
            ),
        )

    @property
    def financial_status_color(self):
        """Get the Bootstrap color class for financial status."""
        color = self.financial_status[1]
        return BOOTSTRAP_COLORS.get(color, color)

    @property
    def has_status_warning(self):
        """Whether the asset is sold or amortized here, but not on Moneybird."""
        if not self.moneybird_asset_id:
            return False
        return DISPOSAL_BY_STATUS.get(self.current_status) != (self.disposal or None)

    objects = QueryablePropertiesManager()

    def __str__(self):
        category_name = self.category.name_singular if self.category else "Asset"
        size_str = f" ({self.size})" if self.size else ""
        return f"{category_name} {self.name}{size_str}"

    def save(self, *args, **kwargs):
        """Override save to ensure non-commerce assets are always margin assets and clear location if status doesn't allow it."""
        if self.collection and not self.collection.commerce:
            self.is_margin_asset = True

        if self.current_status not in STATES_WITH_LOCATION:
            self.location = None
            self.location_nr = None

        super().save(*args, **kwargs)

    def reset_current_status(self):
        """Forget the cached status, so it is read from the status changes again."""
        for attribute in ("_current_status_cache", "latest_status_from_changes"):
            self.__dict__.pop(attribute, None)

    def clear_location_if_not_allowed(self):
        """Remove the location when the current status does not allow one."""
        if self.current_status in STATES_WITH_LOCATION:
            return
        self.location = None
        self.location_nr = None
        has_location = Asset.objects.filter(pk=self.pk).exclude(
            location__isnull=True, location_nr__isnull=True
        )
        if has_location.exists():
            self.save(update_fields=["location", "location_nr"])

    def get_asset_ledger_account_id(self):
        """Get the appropriate ledger account ID based on margin status."""
        if self.is_margin_asset:
            return settings.MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID
        else:
            return settings.MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID

    @contextmanager
    def _logging_failures(self, action):
        try:
            yield
        except Exception:
            logger.exception("Failed to %s asset %s on Moneybird", action, self.pk)
            raise

    def _check_is_linked(self):
        if not self.moneybird_asset_id:
            raise ValueError(gettext("The asset is not linked to Moneybird."))

    def fetch_from_moneybird(self):
        """
        Take over what Moneybird knows about this asset.

        Returns None if the asset does not exist anymore, and then it is unlinked.
        """
        service = MoneybirdAssetService()
        try:
            data = service.get_asset_financial_info(self.moneybird_asset_id)
        except Administration.NotFound:
            logger.warning(
                "Asset %s (Moneybird ID: %s) not found on Moneybird, unlinking it",
                self.pk,
                self.moneybird_asset_id,
            )
            self.unlink_from_moneybird()
            return None
        self.update_from_moneybird(data)
        return data

    def refresh_from_moneybird(self):
        """Fetch the asset if Moneybird is available, and otherwise return None."""
        if not self.moneybird_asset_id:
            return None
        try:
            return self.fetch_from_moneybird()
        except (
            Administration.ServerError,
            Administration.Throttled,
            Administration.ConnectionError,
            MoneybirdNotConfiguredError,
        ) as e:
            logger.warning("Failed to refresh asset %s from Moneybird: %r", self.pk, e)
        except Exception:
            logger.exception("Failed to refresh asset %s from Moneybird", self.pk)
        return None

    def update_from_moneybird(self, data):
        """Take over the details of an asset on Moneybird."""
        self.moneybird_data = data
        if data.get("purchase_date"):
            self.start_date = date.fromisoformat(data["purchase_date"])
        self.purchase_value_asset = data.get(
            "purchase_value", self.purchase_value_asset
        )
        self.current_value = data.get("current_value", self.current_value)
        margin_account = settings.MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID
        if margin_account and "ledger_account_id" in data:
            self.is_margin_asset = str(data["ledger_account_id"]) == str(margin_account)
        self.disposal = get_disposal_reason(data)
        self.save(
            update_fields=[
                "moneybird_data",
                "start_date",
                "purchase_value_asset",
                "is_margin_asset",
                "disposal",
                "current_value",
            ]
        )

    def unlink_from_moneybird(self, keep_apart=False):
        """
        Forget what we only know from Moneybird, but not the purchase value and date.

        To keep them apart, the asset is not linked again to the same Moneybird asset,
        unless somebody chooses to do that.
        """
        if keep_apart:
            self.moneybird_unlinked_id = self.moneybird_asset_id
        self.moneybird_asset_id = None
        self.moneybird_data = None
        self.disposal = None
        self.current_value = None
        self.save(
            update_fields=[
                "moneybird_asset_id",
                "moneybird_unlinked_id",
                "moneybird_data",
                "disposal",
                "current_value",
            ]
        )

    def create_on_moneybird(self):
        """
        Create a new asset on Moneybird and store the returned asset ID.

        Others have to wait, because it may only be created once.
        """
        if not self.collection.commerce:
            raise ValueError(
                gettext("Only assets in a commerce collection can be on Moneybird.")
            )
        if not self.start_date:
            raise ValueError(gettext("The asset has no purchase date."))
        if not self.purchase_value_asset:
            raise ValueError(gettext("The asset has no purchase value."))
        ledger_account_id = self.get_asset_ledger_account_id()
        if not ledger_account_id:
            raise ValueError(
                gettext("The ledger account for the asset is not configured.")
            )

        with transaction.atomic():
            latest = Asset.objects.select_for_update().filter(pk=self.pk)
            if latest.values_list("moneybird_asset_id", flat=True).get():
                raise ValueError(gettext("The asset already exists on Moneybird."))
            with self._logging_failures("create"):
                data = MoneybirdAssetService().create_asset(
                    name=str(self),
                    ledger_account_id=int(ledger_account_id),
                    purchase_value=float(self.purchase_value_asset),
                    start_date=self.start_date.isoformat(),
                )
            self.moneybird_asset_id = data["id"]
            self.moneybird_data = data
            self.save(update_fields=["moneybird_asset_id", "moneybird_data"])

    def update_on_moneybird(self):
        """Update the asset on Moneybird with current local data."""
        self._check_is_linked()
        value = self.purchase_value_asset
        with self._logging_failures("update"):
            self.moneybird_data = MoneybirdAssetService().update_asset(
                asset_id=self.moneybird_asset_id,
                name=str(self),
                ledger_account_id=self.get_asset_ledger_account_id() or None,
                purchase_date=self.start_date and self.start_date.isoformat(),
                purchase_value=float(value) if value else None,
            )
            self.save(update_fields=["moneybird_data"])

    def delete_from_moneybird(self):
        """Delete the asset from Moneybird, if it still exists there."""
        self._check_is_linked()
        with self._logging_failures("delete"):
            try:
                MoneybirdAssetService().delete_asset(self.moneybird_asset_id)
            except Administration.NotFound:
                pass
            self.unlink_from_moneybird()

    def dispose_on_moneybird(self, reason, disposal_date, comments=""):
        """
        Book off the asset on Moneybird, because it was sold or is out of use.

        The rest of the value goes to "Boekresultaat" if it was sold, and otherwise to
        "Afschrijvingskosten".
        """
        self._check_is_linked()
        service = MoneybirdAssetService()
        dispose, description = {
            DisposalReasons.DIVESTED: (service.divest_asset, "Verkocht"),
            DisposalReasons.OUT_OF_USE: (service.depreciate_asset, "Afgeschreven"),
        }[reason]
        if comments:
            description = f"{description} - {comments}"
        with self._logging_failures("dispose"):
            dispose(self.moneybird_asset_id, disposal_date.isoformat(), description)
        self.disposal = reason
        self.save(update_fields=["disposal"])
        self.refresh_from_moneybird()

    def create_status_change(self, new_status, status_date, comments=""):
        """Create a new status change for this asset."""
        from inventory.models.status_change import StatusChange

        status_change = StatusChange.objects.create(
            asset=self,
            new_status=new_status,
            status_date=status_date,
            comments=comments,
        )

        return status_change

    def get_absolute_url(self):
        return reverse("inventory_frontend:detail", args=[self.id])

    @property
    def moneybird_asset_url(self):
        """Get the Moneybird asset URL if asset ID is available."""
        if self.moneybird_asset_id:
            administration_id = getattr(settings, "MONEYBIRD_ADMINISTRATION_ID", None)
            if administration_id:
                return f"https://moneybird.com/{administration_id}/assets/{self.moneybird_asset_id}"
        return None

    @property
    def moneybird_asset_name(self):
        """Get the asset name from Moneybird data."""
        if self.moneybird_data and isinstance(self.moneybird_data, dict):
            return self.moneybird_data.get("name", self.moneybird_asset_id)
        return self.moneybird_asset_id

    class Meta:
        ordering = ["-created_at", "name"]
        verbose_name = _("asset")
        verbose_name_plural = _("assets")
