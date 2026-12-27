import re

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

PASSWORD = "een-lang-wachtwoord-1"
NEW_PASSWORD = "nog-een-wachtwoord-2"


class AccountPagesTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "viola", "viola@example.com", PASSWORD
        )
        self.dashboard = reverse("inventory_frontend:dashboard")

    def test_login_goes_to_the_overview(self):
        response = self.client.get(reverse("login"))
        self.assertTemplateUsed(response, "auth.html")
        self.assertNotContains(response, "ingelogd als")
        response = self.client.post(
            reverse("login"), {"username": "viola", "password": PASSWORD}
        )
        self.assertRedirects(response, self.dashboard)

    def test_login_returns_to_the_requested_page(self):
        page = reverse("inventory_frontend:list") + "?page=2"
        response = self.client.get(page, follow=True)
        self.assertContains(response, f'name="next" value="{page}"')
        response = self.client.post(
            reverse("login"),
            {"username": "viola", "password": PASSWORD, "next": page},
        )
        self.assertRedirects(response, page, fetch_redirect_response=False)

    def test_only_public_pages_have_the_public_style(self):
        for page in ("login", "new_customers:new-customer"):
            self.assertContains(self.client.get(reverse(page)), "css/public.css")
        self.client.force_login(self.user)
        response = self.client.get(self.dashboard)
        self.assertNotContains(response, "css/public.css")

    def test_wrong_password(self):
        response = self.client.post(
            reverse("login"), {"username": "viola", "password": "fout"}
        )
        self.assertContains(response, "alert-danger")

    def test_admin_login(self):
        response = self.client.get(reverse("admin:index"), follow=True)
        self.assertTemplateUsed(response, "auth.html")
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:index"), follow=True)
        self.assertContains(response, "Je bent ingelogd als viola, maar")
        self.user.is_staff = True
        self.user.save()
        self.client.logout()
        response = self.client.post(
            reverse("admin:login"),
            {
                "username": "viola",
                "password": PASSWORD,
                "next": reverse("admin:index"),
            },
        )
        self.assertRedirects(response, reverse("admin:index"))

    def test_logout(self):
        self.client.force_login(self.user)
        response = self.client.get(self.dashboard)
        self.assertContains(response, f'action="{reverse("logout")}"', count=2)
        response = self.client.post(reverse("logout"))
        self.assertContains(response, "Je bent uitgelogd")
        self.assertEqual(self.client.get(self.dashboard).status_code, 302)

    def test_customer_mode_hides_the_account_menu(self):
        self.client.force_login(self.user)
        self.client.cookies["customer_mode"] = "true"
        response = self.client.get(reverse("inventory_frontend:list"))
        self.assertNotContains(response, reverse("logout"))

    def test_change_password(self):
        self.client.force_login(self.user)
        data = {
            "old_password": PASSWORD,
            "new_password1": NEW_PASSWORD,
            "new_password2": "anders",
        }
        response = self.client.post(reverse("password_change"), data)
        self.assertContains(response, "is-invalid")
        data["new_password2"] = NEW_PASSWORD
        response = self.client.post(reverse("password_change"), data, follow=True)
        self.assertContains(response, "Wachtwoord gewijzigd")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    @override_settings(BASE_URL="https://landolfio.example")
    def test_reset_password(self):
        response = self.client.post(
            reverse("password_reset"), {"email": "viola@example.com"}, follow=True
        )
        self.assertContains(response, "Bekijk je e-mail")
        message = mail.outbox[0]
        self.assertEqual(message.subject, "Kies een nieuw wachtwoord voor Landolfio")
        self.assertIn("Je gebruikersnaam is viola.", message.body)
        path = re.search(r"https://landolfio\.example(/\S+)", message.body)[1]
        response = self.client.get(path, follow=True)
        self.assertContains(response, "Kies een nieuw wachtwoord")
        response = self.client.post(
            response.request["PATH_INFO"],
            {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
            follow=True,
        )
        self.assertContains(response, "Je kunt nu inloggen")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.client.logout()
        response = self.client.get(path)
        self.assertContains(response, "Deze link werkt niet meer")
