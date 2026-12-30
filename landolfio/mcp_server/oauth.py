"""How Claude gets access to the MCP server, on behalf of somebody who logs in."""

from django.conf import settings
from oauth2_provider.cimd import SafeMetadataFetcher
from oauth2_provider.oauth2_validators import OAuth2Validator

SUPPORTED_GRANT_TYPES = ("authorization_code", "refresh_token")


class ClientMetadataFetcher(SafeMetadataFetcher):
    """
    Ignore the ways to get access that a client supports but we do not.

    Claude also mentions the JWT bearer grant, for which the toolkit would refuse it.
    """

    def fetch(self, client_id):
        metadata, max_age = super().fetch(client_id)
        grant_types = metadata.get("grant_types")
        if isinstance(grant_types, list):
            metadata["grant_types"] = [
                grant_type
                for grant_type in grant_types
                if grant_type in SUPPORTED_GRANT_TYPES
            ]
        return metadata, max_age


class ActiveUserValidator(OAuth2Validator):
    """Only accept the tokens of people who can still log in."""

    def validate_bearer_token(self, token, scopes, request):
        is_valid = super().validate_bearer_token(token, scopes, request)
        return bool(is_valid and request.user and request.user.is_active)


def is_for_mcp_server(_request_uri, audiences):
    """
    Whether a token is meant for the MCP server.

    The proxy handles HTTPS, so the URL of the request itself starts with http.
    """
    return settings.OAUTH2_PROVIDER["OAUTH2_PROTECTED_RESOURCE_IDENTIFIER"] in audiences
