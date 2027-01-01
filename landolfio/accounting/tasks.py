import logging
from itertools import batched

from django.tasks import task
from django_scheduled_tasks import cron_task

from accounting.invoices import update_invoices
from accounting.models.contact import Contact, ContactResourceType
from moneybird.administration import Administration, get_moneybird_administration

CONTACTS_PER_REQUEST = 100
MAX_CHECKED_PER_NIGHT = 50
TIMEOUT = (5, 60)

logger = logging.getLogger(__name__)


def delete_gone_contacts(administration, existing):
    """
    Delete unused contacts that were deleted or merged on Moneybird.

    Each one is looked up first, so an incomplete list cannot delete anything.
    """
    missing = Contact.objects.exclude(moneybird_id=None).exclude(
        moneybird_id__in=existing
    )
    unused = [contact for contact in missing if not contact.is_used]
    count = 0
    for contact in unused[:MAX_CHECKED_PER_NIGHT]:
        try:
            administration.get(contact.get_moneybird_path())
        except Administration.NotFound:
            ContactResourceType.delete_from_moneybird(contact.moneybird_id)
            count += 1
        except Administration.Error as e:
            logger.warning(f"Stopped looking for deleted contacts: {e}")
            break
    logger.info(f"Deleted {count} contacts that are gone on Moneybird")


@cron_task(cron_schedule="5 3 * * *")
@task
def sync_contacts(**kwargs):
    """Make our copy of every contact the same as on Moneybird."""
    path = "contacts/synchronization"
    administration = get_moneybird_administration()
    count, failures = 0, []
    try:
        versions = administration.get(
            path, params={"include_archived": "true"}, timeout=TIMEOUT
        )
        # Moneybird may still give the details of a contact that was merged
        existing = {int(v["id"]) for v in administration.get(path, timeout=TIMEOUT)}
        for batch in batched((v["id"] for v in versions), CONTACTS_PER_REQUEST):
            contacts = administration.post(path, {"ids": list(batch)}, timeout=TIMEOUT)
            for data in contacts:
                try:
                    if data.get("archived"):
                        existing.add(int(data["id"]))
                    if int(data["id"]) in existing:
                        ContactResourceType.save_from_moneybird(data)
                        count += 1
                except Exception as e:
                    failures.append(f"{data['id']}: {type(e).__name__}")
    except Administration.Error as e:
        logger.error(f"Failed to fetch contacts: {e}")
        return
    if failures:
        logger.error(f"Failed to save {len(failures)} contacts: {failures[:10]}")
    else:
        delete_gone_contacts(administration, existing)
    logger.info(f"{count} contacts are the same as on Moneybird")


@cron_task(cron_schedule="45 3 * * *")
@task
def sync_invoices(**kwargs):
    """Make our copy of the deposits on invoices the same as on Moneybird."""
    try:
        count = update_invoices(get_moneybird_administration())
    except (Administration.Error, ValueError) as e:
        logger.error(f"Failed to fetch invoices: {e}")
        return
    logger.info(f"{count} invoices changed")
