import logging
from datetime import timedelta

from django.tasks import task
from django.utils import timezone
from django_scheduled_tasks import cron_task
from django_scheduled_tasks.base import scheduler
from django_tasks_db.models import DBTaskResult
from sentry_sdk.crons import capture_checkin
from sentry_sdk.crons.consts import MonitorStatus

CHECK_SCHEDULE = "0 5 * * *"

logger = logging.getLogger(__name__)


@cron_task(cron_schedule=CHECK_SCHEDULE)
@task
def check_nightly_tasks(**kwargs):
    """
    Report the nightly tasks that did not finish.

    Sentry expects to hear from this task every night, so it also notices when no
    task runs at all.
    """
    finished = DBTaskResult.objects.successful().filter(
        finished_at__gte=timezone.now() - timedelta(days=1)
    )
    expected = {schedule.get_task_name() for schedule in scheduler.schedules}
    expected.remove(check_nightly_tasks.module_path)
    missing = expected.difference(finished.values_list("task_path", flat=True))
    if missing:
        logger.error(f"Nightly tasks did not finish: {', '.join(sorted(missing))}")
    capture_checkin(
        monitor_slug="nightly-tasks",
        status=MonitorStatus.OK,
        monitor_config={
            "schedule": {"type": "crontab", "value": CHECK_SCHEDULE},
            "timezone": "UTC",
            "checkin_margin": 60,
            "failure_issue_threshold": 1,
            "recovery_threshold": 1,
        },
    )
