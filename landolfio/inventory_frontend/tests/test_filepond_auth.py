from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase


class FilepondAuthTest(TestCase):
    def test_anonymous_requests_are_rejected(self):
        requests = [
            ("get", "/fp/load/?id=abc"),
            ("get", "/fp/restore/?id=abc"),
            ("post", "/fp/process/"),
            ("delete", "/fp/revert/"),
            ("patch", "/fp/patch/abcdefghijklmnopqrstuv"),
        ]
        for method, url in requests:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 403)

    def test_fetch_endpoint_is_disabled(self):
        user = get_user_model().objects.create_user(username="staff", password="pw")
        self.client.force_login(user)
        url = "/fp/fetch/?target=http://169.254.169.254/latest/meta-data/"
        with mock.patch("django_drf_filepond.views.requests") as mock_requests:
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.head(url).status_code, 404)
            mock_requests.get.assert_not_called()
            mock_requests.head.assert_not_called()

    def test_authenticated_requests_pass_permission_check(self):
        user = get_user_model().objects.create_user(username="staff", password="pw")
        self.client.force_login(user)
        response = self.client.get("/fp/load/?id=abc")
        self.assertNotIn(response.status_code, (401, 403))
