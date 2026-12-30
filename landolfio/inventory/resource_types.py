import logging

from moneybird.resource_types import MoneybirdResourceType
from inventory.models.asset import Asset
from inventory.models.purchase import AssetPeriod
from inventory.services import find_unique_unlinked_asset_for_moneybird_name

logger = logging.getLogger(__name__)


class AssetResourceType(MoneybirdResourceType):
    entity_type = "company_assets_asset"
    api_path = "assets"
    model = Asset

    @classmethod
    def process_webhook_event(
        cls,
        resource_id: str,
        data: dict,
        event: str,
    ):
        # If no data, the asset was deleted
        if not data:
            return cls.delete_from_moneybird(resource_id)

        period = AssetPeriod.objects.filter(moneybird_asset_id=resource_id).first()
        if period is not None:
            period.fetch_from_moneybird()
            return period.asset

        # Check if asset already exists locally
        try:
            asset = cls.model.objects.get(moneybird_asset_id=resource_id)
            if asset.fetch_from_moneybird() is None:
                return asset

            # If this is a created event and the name doesn't match, update Moneybird
            if event == "company_assets_asset_created":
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
            if asset.fetch_from_moneybird() is None:
                return asset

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
        unlinked = cls.model.objects.filter(moneybird_asset_id__isnull=True)
        unlinked = unlinked.exclude(moneybird_unlinked_id=resource_id)
        try:
            return unlinked.get(name__iexact=moneybird_name)
        except cls.model.DoesNotExist:
            pass
        except cls.model.MultipleObjectsReturned:
            logger.warning(
                f"Multiple assets found with name '{moneybird_name}', cannot auto-link"
            )
            return None

        # Fallback: local asset name appears as a whole word inside the
        # Moneybird name (e.g. Moneybird "Viool V11" -> local "V11").
        asset, matches = find_unique_unlinked_asset_for_moneybird_name(
            moneybird_name, unlinked
        )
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
        for period in AssetPeriod.objects.filter(moneybird_asset_id=resource_id):
            period.moneybird_asset_id = None
            period.moneybird_data = None
            period.current_value = None
            period.save()
        try:
            asset = cls.model.objects.get(moneybird_asset_id=resource_id)
            logger.info(
                f"Unlinking local asset '{asset.name}' from deleted Moneybird asset"
            )
            asset.unlink_from_moneybird()
        except cls.model.DoesNotExist:
            pass
