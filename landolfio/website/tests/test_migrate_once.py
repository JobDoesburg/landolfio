from io import StringIO

from django.core.management import call_command
from django.test import TestCase


class MigrateOnceTest(TestCase):
    def test_migrates_and_releases_the_lock(self):
        for _attempt in range(2):
            call_command("migrate_once", stdout=StringIO())
