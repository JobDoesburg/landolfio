from django.tasks import task
from django_scheduled_tasks import cron_task
from oauth2_provider.models import clear_expired


@cron_task(cron_schedule="0 4 * * *")
@task
def clear_expired_tokens(**kwargs):
    """Delete the access of apps that has expired."""
    clear_expired()
