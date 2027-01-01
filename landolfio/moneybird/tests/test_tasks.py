import json
import os
import subprocess
import sys
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.tasks import TaskResultStatus
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from django_scheduled_tasks.base import scheduler
from django_tasks_db.models import DBTaskResult

from moneybird.tasks import check_nightly_tasks

SCHEDULE_SCRIPT = """
import json

import django

django.setup()

from django_scheduled_tasks.base import scheduler

print(json.dumps([schedule.get_task_name() for schedule in scheduler.schedules]))
"""


class ScheduleTest(SimpleTestCase):
    def test_every_nightly_task_is_scheduled(self):
        """The scheduler only knows tasks of modules that are imported at the start."""
        result = subprocess.run(
            [sys.executable, "-c", SCHEDULE_SCRIPT],
            cwd=settings.BASE_DIR,
            env=os.environ,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertCountEqual(
            json.loads(result.stdout.splitlines()[-1]),
            [
                "assistant.tasks.check_for_problems",
                "accounting.tasks.sync_contacts",
                "accounting.tasks.sync_invoices",
                "inventory.tasks.link_subscriptions_to_assets",
                "inventory.tasks.sync_subscriptions",
                "inventory.tasks.sync_unlinked_moneybird_assets",
                "mcp_server.tasks.clear_expired_tokens",
                "moneybird.tasks.check_nightly_tasks",
            ],
        )


class CheckNightlyTasksTest(TestCase):
    def setUp(self):
        patch = mock.patch("moneybird.tasks.capture_checkin")
        self.capture_checkin = patch.start()
        self.addCleanup(patch.stop)
        for schedule in scheduler.schedules:
            if schedule.task != check_nightly_tasks:
                self.finish(schedule.get_task_name())

    def finish(self, path):
        DBTaskResult.objects.create(
            task_path=path,
            status=TaskResultStatus.SUCCESSFUL,
            finished_at=timezone.now(),
            run_after=timezone.now(),
            args_kwargs={"args": [], "kwargs": {}},
            backend_name="default",
        )

    def test_nothing_is_reported_if_everything_finished(self):
        with self.assertNoLogs("moneybird.tasks", level="ERROR"):
            check_nightly_tasks.call()
        self.capture_checkin.assert_called_once()

    def test_tasks_that_did_not_finish_are_reported(self):
        results = DBTaskResult.objects.filter(
            task_path="accounting.tasks.sync_contacts"
        )
        changes = {
            "failed": {"status": TaskResultStatus.FAILED},
            "too long ago": {"finished_at": timezone.now() - timedelta(days=2)},
        }
        for name, change in changes.items():
            with self.subTest(name):
                results.update(
                    **{
                        "status": TaskResultStatus.SUCCESSFUL,
                        "finished_at": timezone.now(),
                    }
                    | change
                )
                with self.assertLogs("moneybird.tasks", level="ERROR") as logs:
                    check_nightly_tasks.call()
                self.assertIn("accounting.tasks.sync_contacts", logs.output[0])
                self.assertNotIn("inventory", logs.output[0])
        self.assertEqual(self.capture_checkin.call_count, 2)
