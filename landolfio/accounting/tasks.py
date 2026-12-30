import logging
from itertools import batched

from django.tasks import task
from django_scheduled_tasks import cron_task

from accounting.models.contact import ContactResourceType
from moneybird.administration import Administration, get_moneybird_administration

CONTACTS_PER_REQUEST = 100
TIMEOUT = (5, 60)

logger = logging.getLogger(__name__)


@cron_task(cron_schedule="5 3 * * *")
@task
def sync_contacts(**kwargs):
    """Make our copy of every contact the same as on Moneybird. Nothing is deleted."""
    path = "contacts/synchronization"
    administration = get_moneybird_administration()
    count, failures = 0, []
    try:
        versions = administration.get(
            path, params={"include_archived": "true"}, timeout=TIMEOUT
        )
        for batch in batched((v["id"] for v in versions), CONTACTS_PER_REQUEST):
            contacts = administration.post(path, {"ids": list(batch)}, timeout=TIMEOUT)
            for data in contacts:
                try:
                    ContactResourceType.save_from_moneybird(data)
                    count += 1
                except Exception as e:
                    failures.append(f"{data['id']}: {type(e).__name__}")
    except Administration.Error as e:
        logger.error(f"Failed to fetch contacts: {e}")
    if failures:
        logger.error(f"Failed to save {len(failures)} contacts: {failures[:10]}")
    logger.info(f"{count} contacts are the same as on Moneybird")
