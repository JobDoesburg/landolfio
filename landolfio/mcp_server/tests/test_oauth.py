import base64
import hashlib
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from oauth2_provider.cimd import SafeMetadataFetcher
from oauth2_provider.models import AccessToken, Application, RefreshToken

BASE_URL = "http://localhost:8000"
CLIENT_ID = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CLAUDE = {
    "client_id": CLIENT_ID,
    "client_name": "Claude",
    "redirect_uris": [CALLBACK],
    "grant_types": [
        "authorization_code",
        "refresh_token",
        "urn:ietf:params:oauth:grant-type:jwt-bearer",
    ],
    "response_types": ["code"],
    "token_endpoint_auth_method": "none",
}
VERIFIER = "v" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .rstrip(b"=")
    .decode()
)


def get_filled_in(form):
    return {name: value for name, value in form.initial.items() if value is not None}


class OAuthTest(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("job", password="password")
        patcher = mock.patch.object(
            SafeMetadataFetcher,
            "fetch",
            side_effect=lambda client_id: (dict(CLAUDE, client_id=client_id), 300),
        )
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)

    def get_params(self, **kwargs):
        return {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": CALLBACK,
            "scope": "landolfio",
            "state": "state",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "resource": f"{BASE_URL}/mcp",
            **kwargs,
        }

    def authorize(self, **kwargs):
        self.client.force_login(self.user)
        url = reverse("oauth2_provider:authorize")
        form = self.client.get(url, self.get_params(**kwargs)).context["form"]
        return self.client.post(url, get_filled_in(form) | {"allow": "true"})

    def request_token(self, **kwargs):
        return self.client.post(
            reverse("oauth2_provider:token"), {"client_id": CLIENT_ID, **kwargs}
        )

    def connect(self, **kwargs):
        response = self.authorize(**kwargs)
        query = parse_qs(urlsplit(response.url).query)
        self.assertEqual(query["state"], ["state"])
        self.assertEqual(query["iss"], [BASE_URL])
        response = self.request_token(
            grant_type="authorization_code",
            code=query["code"][0],
            redirect_uri=CALLBACK,
            code_verifier=VERIFIER,
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.client.logout()
        return response.json()

    def ping(self, token):
        return self.client.post(
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            content_type="application/json",
            headers={"Authorization": f"Bearer {token}"} if token else {},
        )

    def test_metadata_can_be_found_from_the_endpoint(self):
        response = self.ping(None)
        self.assertEqual(response.status_code, 401)
        url = f"{BASE_URL}/.well-known/oauth-protected-resource/mcp"
        self.assertIn(f'resource_metadata="{url}"', response["WWW-Authenticate"])

        resource = self.client.get(urlsplit(url).path).json()
        self.assertEqual(resource["resource"], f"{BASE_URL}/mcp")
        self.assertEqual(resource["authorization_servers"], [BASE_URL])
        self.assertEqual(resource["scopes_supported"], ["landolfio"])

        server = self.client.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(server["issuer"], BASE_URL)
        self.assertEqual(
            server["authorization_endpoint"], f"{BASE_URL}/oauth/authorize/"
        )
        self.assertTrue(server["client_id_metadata_document_supported"])
        self.assertEqual(server["token_endpoint_auth_methods_supported"], ["none"])
        self.assertEqual(server["code_challenge_methods_supported"], ["S256"])
        self.assertNotIn("registration_endpoint", server)

    def test_have_to_log_in_first(self):
        response = self.client.get(
            reverse("oauth2_provider:authorize"), self.get_params()
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_ask_for_permission(self):
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("oauth2_provider:authorize"), self.get_params()
        )
        self.assertContains(response, "<strong>Claude</strong>")
        self.assertContains(response, "<strong>claude.ai</strong>")
        self.assertContains(response, "<strong>job</strong>")

    def test_refuse_permission(self):
        self.client.force_login(self.user)
        url = reverse("oauth2_provider:authorize")
        form = self.client.get(url, self.get_params()).context["form"]
        response = self.client.post(url, get_filled_in(form))
        self.assertIn("error=access_denied", response.url)

    def test_connect_and_refresh(self):
        tokens = self.connect()
        self.assertEqual(self.ping(tokens["access_token"]).status_code, 200)
        response = self.request_token(
            grant_type="refresh_token", refresh_token=tokens["refresh_token"]
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotEqual(response.json()["refresh_token"], tokens["refresh_token"])
        self.assertEqual(self.ping(response.json()["access_token"]).status_code, 200)

    def test_wrong_verifier(self):
        code = parse_qs(urlsplit(self.authorize().url).query)["code"][0]
        response = self.request_token(
            grant_type="authorization_code",
            code=code,
            redirect_uri=CALLBACK,
            code_verifier="w" * 64,
        )
        self.assertEqual(response.status_code, 400)

    def test_token_for_another_resource(self):
        tokens = self.connect(resource="https://example.com/mcp")
        self.assertEqual(self.ping(tokens["access_token"]).status_code, 401)

    def test_user_that_is_not_active(self):
        tokens = self.connect()
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.ping(tokens["access_token"]).status_code, 401)

    def test_client_of_another_site(self):
        self.client.force_login(self.user)
        params = self.get_params(client_id="https://example.com/client")
        response = self.client.get(reverse("oauth2_provider:authorize"), params)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Application.objects.exists())
        self.fetch.assert_not_called()

    def test_redirect_to_another_site(self):
        self.client.force_login(self.user)
        params = self.get_params(redirect_uri="https://example.com/callback")
        response = self.client.get(reverse("oauth2_provider:authorize"), params)
        self.assertEqual(response.status_code, 400)

    def test_claude_code_uses_any_local_port(self):
        self.fetch.side_effect = lambda client_id: (
            dict(
                CLAUDE,
                client_id=client_id,
                redirect_uris=["http://localhost/callback"],
            ),
            300,
        )
        response = self.authorize(redirect_uri="http://localhost:3118/callback")
        self.assertTrue(response.url.startswith("http://localhost:3118/callback?"))

    def test_disconnect(self):
        tokens = self.connect()
        self.client.force_login(self.user)
        response = self.client.get(reverse("oauth2_provider:authorized-token-list"))
        self.assertContains(response, "Claude")
        token = AccessToken.objects.get()
        url = reverse("oauth2_provider:authorized-token-delete", args=[token.pk])

        other = get_user_model().objects.create_user("other")
        self.client.force_login(other)
        self.assertEqual(self.client.post(url).status_code, 404)

        self.client.force_login(self.user)
        self.assertRedirects(
            self.client.post(url), reverse("oauth2_provider:authorized-token-list")
        )
        self.assertEqual(self.ping(tokens["access_token"]).status_code, 401)
        self.assertFalse(RefreshToken.objects.filter(revoked=None).exists())
