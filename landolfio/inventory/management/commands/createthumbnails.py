from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import connection

from inventory.models.attachment import Attachment
from inventory.thumbnails import create_thumbnail


def _create(attachment):
    try:
        return create_thumbnail(attachment)
    finally:
        connection.close()


class Command(BaseCommand):
    help = "Create missing thumbnails for all image attachments"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int)
        parser.add_argument("--workers", type=int, default=1)

    def handle(self, *args, **options):
        attachments = Attachment.objects.filter(thumbnail="").order_by("-pk")
        pending = [a for a in attachments if a.is_image][: options["limit"]]
        total = len(pending)
        created = 0

        def results():
            if options["workers"] == 1:
                yield from map(create_thumbnail, pending)
                return
            with ThreadPoolExecutor(options["workers"]) as pool:
                yield from pool.map(_create, pending)

        for index, success in enumerate(results(), start=1):
            created += success
            if index % 500 == 0:
                self.stdout.write(f"{index}/{total}")

        self.stdout.write(
            self.style.SUCCESS(f"Created {created} of {total} missing thumbnails.")
        )
