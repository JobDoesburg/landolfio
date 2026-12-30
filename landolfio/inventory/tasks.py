import logging
from itertools import count

from django.conf import settings
from django.db import transaction
from django.tasks import task
from django_scheduled_tasks import cron_task

from accounting.models import Subscription
from accounting.models.subscription import SubscriptionResourceType
from inventory.models.asset import Asset
from inventory.models.attachment import Attachment
from inventory.models.purchase import AssetPeriod
from inventory.moneybird import MoneybirdAssetService
from inventory.services import (
    MIN_ASSET_NAME_LENGTH_FOR_FUZZY_LINK,
    find_unique_unlinked_asset_for_moneybird_name,
)
from inventory.subscriptions import link_subscriptions
from inventory.thumbnails import create_thumbnail
from moneybird.administration import Administration, get_moneybird_administration

RECURRING_INVOICES_PER_PAGE = 100

logger = logging.getLogger(__name__)


@task
def create_attachment_thumbnail(attachment_id):
    attachment = Attachment.objects.filter(pk=attachment_id).first()
    if attachment is not None:
        create_thumbnail(attachment)


@cron_task(cron_schedule="30 3 * * *")
@task
def link_subscriptions_to_assets(**kwargs):
    """Find assets that were added or renumbered after their subscription was saved."""
    link_subscriptions()


def get_running_subscriptions(administration):
    for page in count(1):
        invoices = administration.get(
            "recurring_sales_invoices",
            params={
                "filter": "state:active,include_subscriptions:true",
                "per_page": RECURRING_INVOICES_PER_PAGE,
                "page": page,
            },
        )
        yield from filter(None, (invoice.get("subscription") for invoice in invoices))
        if len(invoices) < RECURRING_INVOICES_PER_PAGE:
            return


@cron_task(cron_schedule="15 3 * * *")
@task
def sync_subscriptions(**kwargs):
    """Fetch subscriptions, and the end of subscriptions, that no webhook told us about."""
    try:
        running = {
            int(subscription["id"]): subscription
            for subscription in get_running_subscriptions(
                get_moneybird_administration()
            )
        }
    except (
        Administration.ServerError,
        Administration.Throttled,
        Administration.ConnectionError,
    ) as e:
        logger.warning(f"Failed to fetch subscriptions: {e}")
        return

    known = Subscription.objects.exclude(moneybird_id=None)
    missing = running.keys() - set(known.values_list("moneybird_id", flat=True))
    maybe_ended = known.filter(end_date=None).exclude(moneybird_id__in=running)
    updates = [
        *(
            (pk, SubscriptionResourceType.create_from_moneybird, running[pk])
            for pk in missing
        ),
        *(
            (s.moneybird_id, Subscription.refresh_from_moneybird, s)
            for s in maybe_ended
        ),
    ]
    for moneybird_id, update, argument in updates:
        try:
            update(argument)
        except Administration.Throttled as e:
            logger.warning(f"Stopped fetching subscriptions: {e}")
            return
        except Exception as e:
            logger.warning(f"Failed to fetch subscription {moneybird_id}: {e!r}")
    logger.info(
        f"{len(running)} running subscriptions, {len(missing)} of them were missing"
    )


def rename_on_moneybird(mb, moneybird_id, name, stats):
    try:
        mb.update_asset(moneybird_id, name=name)
    except Exception as e:
        logger.warning(f"Failed to rename Moneybird asset {moneybird_id}: {e!r}")
    else:
        stats["renamed"] += 1


@cron_task(cron_schedule="0 3 * * *")  # 3 AM every day
@task
def sync_unlinked_moneybird_assets(**kwargs):
    """
    Fetch all Moneybird assets and link unlinked ones to local assets.
    Runs nightly at 3 AM.
    """
    if kwargs:
        logger.warning("Ignoring unexpected task kwargs: %s", sorted(kwargs))
    logger.info("Starting Moneybird asset sync task")

    mb = MoneybirdAssetService()

    # Track statistics
    stats = {
        "total_fetched": 0,
        "already_linked": 0,
        "newly_linked": 0,
        "renamed": 0,
        "unmatched": [],
    }

    # Fetch from both ledger accounts
    ledger_accounts = [
        settings.MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID,
        settings.MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID,
    ]
    ledger_accounts = [la for la in ledger_accounts if la]

    if not ledger_accounts:
        logger.error("No ledger accounts configured, skipping sync")
        return stats

    # Get all linked Moneybird IDs once (stored as BigInteger; compare as str throughout)
    linked_mb_ids = {
        str(mb_id)
        for mb_id in Asset.objects.filter(moneybird_asset_id__isnull=False).values_list(
            "moneybird_asset_id", flat=True
        )
    } | {
        str(mb_id)
        for mb_id in AssetPeriod.objects.filter(
            moneybird_asset_id__isnull=False
        ).values_list("moneybird_asset_id", flat=True)
    }

    names = {
        str(asset.moneybird_asset_id): str(asset)
        for asset in Asset.objects.filter(
            moneybird_asset_id__isnull=False
        ).select_related("category", "size")
    }

    # Get all unlinked local assets once (excluding empty/very short names)
    unlinked_local_assets = [
        asset
        for asset in Asset.objects.filter(moneybird_asset_id__isnull=True)
        if asset.name
        and len(asset.name.strip()) >= MIN_ASSET_NAME_LENGTH_FOR_FUZZY_LINK
    ]

    for ledger_account_id in ledger_accounts:
        logger.info(f"Fetching assets from ledger account {ledger_account_id}")

        try:
            assets = mb.list_assets(ledger_account_id=int(ledger_account_id))
        except (
            Administration.ServerError,
            Administration.Throttled,
            Administration.ConnectionError,
        ) as e:
            logger.warning(
                f"Failed to fetch assets from ledger account {ledger_account_id}: {e}"
            )
            continue
        except Exception as e:
            logger.error(
                f"Failed to fetch assets from ledger account {ledger_account_id}: {e}"
            )
            continue

        logger.info(f"Found {len(assets)} assets in ledger account {ledger_account_id}")

        for mb_asset in assets:
            stats["total_fetched"] += 1
            mb_id = str(mb_asset["id"])
            mb_name = mb_asset.get("name", "")

            # Check if already linked
            if mb_id in linked_mb_ids:
                stats["already_linked"] += 1
                if mb_id in names and mb_name != names[mb_id]:
                    rename_on_moneybird(mb, mb_id, names[mb_id], stats)
                continue

            local_asset, matches = find_unique_unlinked_asset_for_moneybird_name(
                mb_name,
                [
                    asset
                    for asset in unlinked_local_assets
                    if str(asset.moneybird_unlinked_id) != mb_id
                ],
            )

            if local_asset is not None:
                try:
                    # Link them atomically
                    with transaction.atomic():
                        local_asset.moneybird_asset_id = mb_id
                        local_asset.save(update_fields=["moneybird_asset_id"])
                        local_asset.refresh_from_moneybird()

                    # Remove from unlinked list and add to linked IDs
                    unlinked_local_assets.remove(local_asset)
                    linked_mb_ids.add(mb_id)

                    stats["newly_linked"] += 1
                    logger.info(
                        f"Linked asset '{local_asset.name}' to Moneybird ID {mb_id}"
                    )
                    if mb_name != str(local_asset):
                        rename_on_moneybird(mb, mb_id, str(local_asset), stats)
                except Exception as e:
                    logger.error(
                        f"Failed to link asset '{local_asset.name}' to Moneybird ID {mb_id}: {e}"
                    )
                    stats["unmatched"].append(
                        {
                            "id": mb_id,
                            "name": mb_name,
                            "reason": "link_failed",
                            "error": str(e),
                        }
                    )

            elif len(matches) > 1:
                logger.warning(
                    f"Multiple local assets match '{mb_name}': {[a.name for a in matches]}, skipping auto-link"
                )
                stats["unmatched"].append(
                    {
                        "id": mb_id,
                        "name": mb_name,
                        "reason": "multiple_matches",
                        "matches": [a.name for a in matches],
                    }
                )
            else:
                stats["unmatched"].append({"id": mb_id, "name": mb_name})

    # Log summary
    logger.info(
        f"Sync complete: {stats['total_fetched']} fetched, "
        f"{stats['already_linked']} already linked, "
        f"{stats['newly_linked']} newly linked, "
        f"{stats['renamed']} renamed, "
        f"{len(stats['unmatched'])} unmatched"
    )

    if stats["unmatched"]:
        logger.info(f"Unmatched assets: {stats['unmatched']}")

    return stats
