import logging

from moneybird.resource_types import MoneybirdResourceType
from moneybird.webhooks.events import WebhookEvent
from inventory.models.asset import Asset
from inventory.models.purchase import AssetPeriod
from inventory.moneybird import MoneybirdAssetService
from inventory.services import find_unique_unlinked_asset_for_moneybird_name

logger = logging.getLogger(__name__)


class AssetResourceType(MoneybirdResourceType):
    entity_type = "company_assets_asset"
    entity_type_name = "asset"
    api_path = "assets"
    public_path = "assets"
    model = Asset
    can_write = False
    can_delete = False
    can_do_full_sync = False

    @classmethod
    def get_model_kwargs(cls, data):
        return {"moneybird_asset_id": str(data["id"])}

    @classmethod
    def get_queryset(cls):
        return cls.model.objects.all()

    @classmethod
    def get_moneybird_ids(cls):
        return [
            str(mb_id)
            for mb_id in cls.get_queryset().values_list("moneybird_asset_id", flat=True)
            if mb_id is not None
        ]

    @classmethod
    def process_webhook_event(
        cls,
        resource_id: str,
        data: dict,
        event: WebhookEvent,
    ):
        # If no data, the asset was deleted
        if not data:
            return cls.delete_from_moneybird(resource_id)

        period = AssetPeriod.objects.filter(moneybird_asset_id=resource_id).first()
        if period is not None:
            period.update_from_moneybird(data)
            return period.asset

        # Check if asset already exists locally
        try:
            asset = cls.get_queryset().get(moneybird_asset_id=resource_id)
            asset.refresh_from_moneybird()

            # If this is a created event and the name doesn't match, update Moneybird
            if event.value == "company_assets_asset_created":
                moneybird_name = data.get("name", "")
                expected_name = str(asset)
                if moneybird_name and moneybird_name != expected_name:
                    logger.info(
                        f"Updating Moneybird asset name from '{moneybird_name}' to '{expected_name}'"
                    )
                    asset.update_on_moneybird()

            return asset
        except cls.model.DoesNotExist:
            # Asset doesn't exist locally - try to find by name and link
            moneybird_name = data.get("name", "")
            if not moneybird_name:
                logger.warning(f"Asset {resource_id} has no name, cannot match")
                return None

            asset = cls._find_local_asset_to_link(moneybird_name, resource_id)
            if asset is None:
                return None

            logger.info(
                f"Linking local asset '{asset.name}' to Moneybird asset {resource_id}"
            )
            asset.moneybird_asset_id = resource_id
            asset.save(update_fields=["moneybird_asset_id"])
            asset.refresh_from_moneybird()

            # Update Moneybird name if it doesn't match local asset representation
            expected_name = str(asset)
            if moneybird_name != expected_name:
                logger.info(
                    f"Updating Moneybird asset name from '{moneybird_name}' to '{expected_name}'"
                )
                asset.update_on_moneybird()

            return asset

    @classmethod
    def _find_local_asset_to_link(cls, moneybird_name: str, resource_id: str):
        # First: exact case-insensitive match on name.
        try:
            return cls.get_queryset().get(
                name__iexact=moneybird_name, moneybird_asset_id__isnull=True
            )
        except cls.model.DoesNotExist:
            pass
        except cls.model.MultipleObjectsReturned:
            logger.warning(
                f"Multiple assets found with name '{moneybird_name}', cannot auto-link"
            )
            return None

        # Fallback: local asset name appears as a whole word inside the
        # Moneybird name (e.g. Moneybird "Viool V11" -> local "V11").
        asset, matches = find_unique_unlinked_asset_for_moneybird_name(moneybird_name)
        if asset is not None:
            return asset
        if len(matches) > 1:
            logger.warning(
                f"Multiple local assets match Moneybird name '{moneybird_name}': "
                f"{[a.name for a in matches]}, cannot auto-link {resource_id}"
            )
        return None

    @classmethod
    def delete_from_moneybird(cls, resource_id: str):
        AssetPeriod.objects.filter(moneybird_asset_id=resource_id).update(
            moneybird_asset_id=None, moneybird_data=None, current_value=None
        )
        try:
            asset = cls.get_queryset().get(moneybird_asset_id=resource_id)
            logger.info(
                f"Unlinking local asset '{asset.name}' from deleted Moneybird asset"
            )
            asset.moneybird_asset_id = None
            asset.moneybird_data = None
            asset.disposal = None
            asset.current_value = None
            asset.save(
                update_fields=[
                    "moneybird_asset_id",
                    "moneybird_data",
                    "disposal",
                    "current_value",
                ]
            )
        except cls.model.DoesNotExist:
            pass
