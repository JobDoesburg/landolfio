"""Tests for the django production settings."""

import json
import os
import subprocess
import sys
from importlib.util import find_spec
from unittest import mock, skipUnless

from django.conf import settings
from django.test import SimpleTestCase, TestCase

MOCK_ENVIRONMENT_PRODUCTION = {
    "LANDOLFIO_SECRET_KEY": "myverysecretkey",
    "LANDOLFIO_ALLOWED_HOSTS": "landolfio.example.com, landolfio2.example.com",
    "POSTGRES_DB": "db",
    "POSTGRES_USER": "user",
    "POSTGRES_PASSWORD": "postgres_password",
    "POSTGRES_HOST": "database",
    "POSTGRES_PORT": "5432",
    "MONEYBIRD_ADMINISTRATION_ID": "060960246",
    "MONEYBIRD_API_KEY": "verysecret_moneybird_key",
    "MONEYBIRD_SYNC_INTERVAL_MINUTES": "5",
    "DJANGO_MEDIA_ROOT": "/media/",
}


@mock.patch.dict(os.environ, MOCK_ENVIRONMENT_PRODUCTION, clear=True)
class ProductionSettingsTest(TestCase):
    """Test the production settings."""

    def test_debug_false(self):
        """The value DEBUG is set to False."""
        # pylint: disable=import-outside-toplevel
        from website.settings import production

        self.assertEqual(production.DEBUG, False)

    @mock.patch.dict(
        os.environ, {"LANDOLFIO_ALLOWED_HOSTS": "a.example.com,b.example.com"}
    )
    def test_allowed_hosts(self):
        """The ALLOWED_HOSTS are parsed correctly."""
        # pylint: disable=import-outside-toplevel
        from website.settings import production

        self.assertEqual(production.ALLOWED_HOSTS, ["a.example.com", "b.example.com"])


SENTRY_SCRIPT = """
import json
import logging

import sentry_sdk
from sentry_sdk.transport import Transport

from website.settings import production


class PrintingTransport(Transport):
    def capture_envelope(self, envelope):
        for item in envelope.items:
            event = item.get_event()
            if event:
                exceptions = event.get("exception", {}).get("values", [])
                crumbs = event["breadcrumbs"]["values"]
                print(
                    json.dumps(
                        {
                            "message": event["logentry"]["formatted"],
                            "exceptions": [e["type"] for e in exceptions],
                            "breadcrumbs": [c["message"] for c in crumbs],
                            "customer_data": "Jansen" in json.dumps(event),
                        }
                    )
                )
            else:
                print(json.dumps({"other": item.type}))


logging.basicConfig(level="INFO")
sentry_sdk.get_client().transport = PrintingTransport()
logging.getLogger("mcp_server.changes").error("customer data")
logging.getLogger("inventory").info("an info")
logging.getLogger("inventory").warning("a warning")


def fail():
    customer = "Jan" + "sen"
    raise ValueError


try:
    fail()
except ValueError:
    logging.getLogger("inventory").exception("Failed to %s", "sell")
logging.error("a plain error")
sentry_sdk.flush()
"""


@skipUnless(find_spec("sentry_sdk"), "sentry-sdk is only installed in production")
class SentryTest(SimpleTestCase):
    """Test what is reported to Sentry."""

    def test_reports_logged_errors(self):
        """Errors that are caught and logged are reported, but MCP changes are not."""
        result = subprocess.run(
            [sys.executable, "-c", SENTRY_SCRIPT],
            cwd=settings.BASE_DIR,
            env={
                **os.environ,
                **MOCK_ENVIRONMENT_PRODUCTION,
                "SENTRY_DSN": "https://key@sentry.invalid/1",
            },
            capture_output=True,
            text=True,
            check=True,
        )

        crumbs = ["an info", "a warning"]
        self.assertEqual(
            [json.loads(line) for line in result.stdout.splitlines()],
            [
                {
                    "message": "Failed to sell",
                    "exceptions": ["ValueError"],
                    "breadcrumbs": crumbs,
                    "customer_data": False,
                },
                {
                    "message": "a plain error",
                    "exceptions": [],
                    "breadcrumbs": [*crumbs, "Failed to sell"],
                    "customer_data": False,
                },
            ],
        )
