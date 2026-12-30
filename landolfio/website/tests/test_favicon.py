"""Tests for the favicon."""

import json
from pathlib import Path

from django.contrib.staticfiles import finders
from django.test import TestCase


class FaviconTest(TestCase):
    def test_favicon_is_at_the_root(self):
        response = self.client.get("/favicon.ico")
        self.assertRedirects(
            response, "/static/img/favicon/favicon.ico", fetch_redirect_response=False
        )

    def test_icons_of_the_manifest_exist(self):
        path = Path(finders.find("img/favicon/site.webmanifest"))
        manifest = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "Landolfio")
        for icon in manifest["icons"]:
            self.assertTrue((path.parent / icon["src"]).is_file())
