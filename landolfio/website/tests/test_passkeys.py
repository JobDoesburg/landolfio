import hashlib
import json
from secrets import token_bytes

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django_otp_webauthn.models import WebAuthnCredential
from webauthn.helpers import bytes_to_base64url

PASSWORD = "een-lang-wachtwoord-1"
APPLE = "fbfc3007154e4ecc8c0b6e020557d7bd"
USER_PRESENT, USER_VERIFIED, HAS_CREDENTIAL = 0x01, 0x04, 0x40


class SoftwarePasskey:
    def __init__(self, origin="https://testserver", host="testserver", verified=True):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.pk = token_bytes(32)
        self.origin = origin
        self.host = host
        self.flags = USER_PRESENT | (USER_VERIFIED if verified else 0)

    def _client_data(self, kind, options):
        data = {"type": kind, "challenge": options["challenge"], "origin": self.origin}
        return json.dumps(data).encode()

    def _authenticator_data(self, flags):
        host = hashlib.sha256(self.host.encode()).digest()
        return host + bytes([flags]) + bytes(4)

    def _response(self, **response):
        pk = bytes_to_base64url(self.pk)
        response = {key: bytes_to_base64url(value) for key, value in response.items()}
        return {"id": pk, "rawId": pk, "type": "public-key", "response": response}

    def create(self, options):
        numbers = self.key.public_key().public_numbers()
        x, y = (n.to_bytes(32, "big") for n in (numbers.x, numbers.y))
        data = self._authenticator_data(self.flags | HAS_CREDENTIAL)
        data += bytes.fromhex(APPLE) + len(self.pk).to_bytes(2, "big") + self.pk
        data += cbor2.dumps({1: 2, 3: -7, -1: 1, -2: x, -3: y})
        attestation = {"fmt": "none", "attStmt": {}, "authData": data}
        return self._response(
            clientDataJSON=self._client_data("webauthn.create", options),
            attestationObject=cbor2.dumps(attestation),
        )

    def get(self, options):
        client_data = self._client_data("webauthn.get", options)
        data = self._authenticator_data(self.flags)
        signed = data + hashlib.sha256(client_data).digest()
        return self._response(
            clientDataJSON=client_data,
            authenticatorData=data,
            signature=self.key.sign(signed, ec.ECDSA(hashes.SHA256())),
        )


@override_settings(OTP_WEBAUTHN_ALLOWED_ORIGINS=["https://testserver"])
class PasskeyTest(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.user = users.create_user("viola", "viola@example.com", PASSWORD)
        self.dashboard = reverse("inventory_frontend:dashboard")

    def add(self, passkey, password=PASSWORD):
        response = self.client.post(
            reverse("passkey_add_begin"), {"password": password}
        )
        if response.status_code != 200:
            return response
        return self.client.post(
            reverse("passkey_add_complete"),
            passkey.create(response.json()),
            content_type="application/json",
        )

    def begin_login(self):
        return self.client.post(reverse("passkey_login_begin")).json()

    def complete_login(self, answer, page=""):
        url = reverse("passkey_login_complete") + (f"?next={page}" if page else "")
        return self.client.post(url, answer, content_type="application/json")

    def add_and_log_out(self, passkey):
        self.client.force_login(self.user)
        self.assertEqual(self.add(passkey).status_code, 200)
        self.client.logout()

    def assertLoggedOut(self):
        self.assertEqual(self.client.get(self.dashboard).status_code, 302)

    def test_add_and_log_in(self):
        passkey = SoftwarePasskey()
        self.add_and_log_out(passkey)
        page = reverse("inventory_frontend:locations")
        response = self.complete_login(passkey.get(self.begin_login()), page)
        self.assertEqual(response.json()["redirect_url"], page)
        self.assertEqual(self.client.get(self.dashboard).status_code, 200)
        response = self.client.get(reverse("passkeys"))
        self.assertContains(response, "Apple (iPhone, iPad of Mac)")
        self.assertContains(response, "Laatst gebruikt op")

    def test_login_only_redirects_within_the_site(self):
        passkey = SoftwarePasskey()
        self.add_and_log_out(passkey)
        answer = passkey.get(self.begin_login())
        response = self.complete_login(answer, "https://evil.example/")
        self.assertEqual(response.json()["redirect_url"], self.dashboard)

    def test_adding_requires_the_password(self):
        self.client.force_login(self.user)
        response = self.add(SoftwarePasskey(), "fout")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "incorrect_password")
        response = self.client.post(
            reverse("passkey_add_complete"), {}, content_type="application/json"
        )
        self.assertEqual(response.json()["code"], "invalid_state")
        self.client.logout()
        self.assertEqual(self.add(SoftwarePasskey()).status_code, 403)
        self.assertFalse(WebAuthnCredential.objects.exists())

    def test_adding_requires_a_fingerprint_face_or_pin(self):
        self.client.force_login(self.user)
        response = self.add(SoftwarePasskey(verified=False))
        self.assertEqual(response.status_code, 422)

    def test_second_passkey_after_logging_in_with_the_password(self):
        self.add_and_log_out(SoftwarePasskey())
        self.client.force_login(self.user)
        self.assertEqual(self.add(SoftwarePasskey()).status_code, 200)
        self.assertEqual(WebAuthnCredential.objects.count(), 2)

    def use_only_passkeys(self):
        self.user.set_unusable_password()
        self.user.save()

    def test_without_password(self):
        passkey = SoftwarePasskey()
        self.add_and_log_out(passkey)
        self.use_only_passkeys()
        login = {"username": "viola", "password": PASSWORD}
        self.client.post(reverse("login"), login)
        self.assertLoggedOut()
        self.client.post(reverse("password_reset"), {"email": "viola@example.com"})
        self.assertEqual(len(mail.outbox), 0)

        self.complete_login(passkey.get(self.begin_login()))
        response = self.client.get(reverse("passkeys"))
        self.assertContains(response, "Nog een toevoegen")
        self.assertContains(response, "Je kunt je enige passkey niet verwijderen")
        self.assertNotContains(response, "Je wachtwoord, ter controle")
        response = self.client.get(self.dashboard)
        self.assertNotContains(response, reverse("password_change"))

        url = reverse("passkey_delete", args=[WebAuthnCredential.objects.get().pk])
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(self.add(SoftwarePasskey(), "").status_code, 200)
        self.assertRedirects(self.client.post(url), reverse("passkeys"))
        self.assertEqual(WebAuthnCredential.objects.count(), 1)

    def test_adding_without_password_requires_an_existing_passkey(self):
        self.add_and_log_out(SoftwarePasskey())
        self.use_only_passkeys()
        self.client.force_login(self.user)
        self.assertEqual(self.add(SoftwarePasskey(), "").status_code, 403)
        self.assertEqual(WebAuthnCredential.objects.count(), 1)
        response = self.client.get(reverse("passkeys"))
        self.assertContains(response, "Log dan eerst uit")
        self.assertNotContains(response, "Nog een toevoegen")

    def test_answer_works_once(self):
        passkey = SoftwarePasskey()
        self.add_and_log_out(passkey)
        answer = passkey.get(self.begin_login())
        self.assertEqual(self.complete_login(answer).status_code, 200)
        self.client.logout()
        self.assertEqual(self.complete_login(answer).status_code, 400)
        self.begin_login()
        self.assertEqual(self.complete_login(answer).status_code, 422)
        self.assertLoggedOut()

    def test_wrong_key_site_or_verification(self):
        passkey = SoftwarePasskey()
        self.add_and_log_out(passkey)
        stolen_id = SoftwarePasskey()
        stolen_id.pk = passkey.pk
        other_site = SoftwarePasskey(origin="https://evil.example")
        other_site.pk, other_site.key = passkey.pk, passkey.key
        other_host = SoftwarePasskey(host="evil.example")
        other_host.pk, other_host.key = passkey.pk, passkey.key
        unverified = SoftwarePasskey(verified=False)
        unverified.pk, unverified.key = passkey.pk, passkey.key
        for attempt in (stolen_id, other_site, other_host, unverified):
            response = self.complete_login(attempt.get(self.begin_login()))
            self.assertEqual(response.status_code, 422)
            self.assertLoggedOut()

    def test_inactive_user(self):
        passkey = SoftwarePasskey()
        self.add_and_log_out(passkey)
        self.user.is_active = False
        self.user.save()
        response = self.complete_login(passkey.get(self.begin_login()))
        self.assertEqual(response.status_code, 403)
        self.assertLoggedOut()

    def test_remove(self):
        passkey = SoftwarePasskey()
        self.add_and_log_out(passkey)
        url = reverse("passkey_delete", args=[WebAuthnCredential.objects.get().pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        other = get_user_model().objects.create_user("cello", password=PASSWORD)
        self.client.force_login(other)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertNotContains(self.client.get(reverse("passkeys")), "Apple")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse("passkeys"))
        self.client.logout()
        response = self.complete_login(passkey.get(self.begin_login()))
        self.assertEqual(response.json()["code"], "credential_not_found")

    def test_login_page_offers_passkeys(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, "Inloggen met een passkey")
        self.client.force_login(self.user)
        response = self.client.get(reverse("login"))
        self.assertNotContains(response, "Inloggen met een passkey")
