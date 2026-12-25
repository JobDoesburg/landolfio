from django.core.management.base import BaseCommand

from inventory.models.asset import STATES_WITH_LOCATION, Asset


class Command(BaseCommand):
    help = "Clear the location of assets whose status does not allow a location"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        cleared = 0
        for asset in Asset.objects.filter(location__isnull=False):
            if asset.current_status in STATES_WITH_LOCATION:
                continue
            self.stdout.write(f"{asset.name}: {asset.location}")
            cleared += 1
            if not options["dry_run"]:
                asset.clear_location_if_not_allowed()
        self.stdout.write(self.style.SUCCESS(f"{cleared} assets with a stale location"))
