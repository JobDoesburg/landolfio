from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse


class AdminTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("admin", password="x")

    def setUp(self):
        self.client.force_login(self.admin)
        self.request = RequestFactory().get("/admin/")
        self.request.user = self.admin

    def test_every_page_opens(self):
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        for app in admin.site.get_app_list(self.request):
            self.assertEqual(self.client.get(app["app_url"]).status_code, 200)
            for model in app["models"]:
                for url in filter(None, (model["admin_url"], model["add_url"])):
                    with self.subTest(url=url):
                        self.assertEqual(
                            self.client.get(url, follow=True).status_code, 200
                        )

    def test_own_apps_come_first(self):
        labels = [app["app_label"] for app in admin.site.get_app_list(self.request)]
        self.assertEqual(labels[:2], ["inventory", "tickets"])

    def test_dutch_names(self):
        response = self.client.get(
            reverse("admin:index"), headers={"accept-language": "nl"}
        )
        self.assertContains(response, "Geplande taken")
        self.assertContains(response, "Wijzigen")
        self.assertNotContains(response, "Soort wijziging")
        url = reverse("admin:django_otp_webauthn_webauthncredential_changelist")
        response = self.client.get(url, headers={"accept-language": "nl"})
        self.assertContains(response, "Selecteer passkey om te wijzigen")
