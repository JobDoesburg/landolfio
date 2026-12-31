import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from django.test import SimpleTestCase

from moneybird.administration import Administration, HttpsAdministration


class ThrottlingHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(429)
        self.send_header("Retry-After", str(int(time.time()) + 300))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class ThrottlingTest(SimpleTestCase):
    def test_does_not_sleep_until_the_timestamp_of_moneybird(self):
        server = HTTPServer(("127.0.0.1", 0), ThrottlingHandler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        administration = HttpsAdministration("key", 1)
        administration.session.trust_env = False
        adapter = administration.session.get_adapter("https://moneybird.com")
        administration.session.mount("http://", adapter)
        url = f"http://127.0.0.1:{server.server_port}/"
        with (
            mock.patch.object(administration, "_build_url", return_value=url),
            mock.patch("urllib3.util.retry.time.sleep") as sleep,
            self.assertRaises(Administration.Throttled),
        ):
            administration.get("contacts")
        sleep.assert_not_called()
