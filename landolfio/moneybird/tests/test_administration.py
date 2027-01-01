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


class FileHandler(BaseHTTPRequestHandler):
    received = b""

    def do_GET(self):
        if self.path == "/file":
            content = b"%PDF-"
            self.send_response(200)
        else:
            content = b""
            self.send_response(302)
            self.send_header("Location", "/file")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        FileHandler.received = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class AdministrationTest(SimpleTestCase):
    def connect(self, handler):
        server = HTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        administration = HttpsAdministration("key", 1)
        administration.session.trust_env = False
        adapter = administration.session.get_adapter("https://moneybird.com")
        administration.session.mount("http://", adapter)
        url = f"http://127.0.0.1:{server.server_port}/"
        patch = mock.patch.object(administration, "_build_url", return_value=url)
        patch.start()
        self.addCleanup(patch.stop)
        return administration

    def test_does_not_sleep_until_the_timestamp_of_moneybird(self):
        administration = self.connect(ThrottlingHandler)
        with (
            mock.patch("urllib3.util.retry.time.sleep") as sleep,
            self.assertRaises(Administration.Throttled),
        ):
            administration.get("contacts")
        sleep.assert_not_called()

    def test_files(self):
        administration = self.connect(FileHandler)
        self.assertEqual(administration.download("x"), b"%PDF-")
        administration.upload("x", ("bon.jpg", b"photo"))
        self.assertIn(b'name="file"; filename="bon.jpg"', FileHandler.received)
        with self.assertRaises(Administration.Throttled):
            self.connect(ThrottlingHandler).download("x")
