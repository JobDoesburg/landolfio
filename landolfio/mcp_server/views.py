"""
The endpoint of the Model Context Protocol, over stateless streamable HTTP.

Clients of the 2026-07-28 version send their version with every request. Older clients
start with `initialize`, and need nothing else because there are no sessions.
"""

import base64
import binascii
import json
import logging
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from oauth2_provider import views as oauth_views
from oauth2_provider.decorators import protected_resource_metadata

from mcp_server.oauth import ActiveUserValidator
from mcp_server.tools import INSTRUCTIONS, TOOLS, ToolError, call_tool

logger = logging.getLogger(__name__)

MODERN_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER_INFO = {"name": "landolfio", "title": "Landolfio", "version": "1.0.0"}
CAPABILITIES = {"tools": {}}
META_PREFIX = "io.modelcontextprotocol/"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022


class McpError(Exception):
    def __init__(self, code, message, status=400, data=None):
        super().__init__(message)
        self.status = status
        self.error = {"code": code, "message": message}
        if data is not None:
            self.error["data"] = data


class AuthorizationView(oauth_views.AuthorizationView):
    """Ask the user whether an app gets access, and show to which site it goes."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["redirect_host"] = urlsplit(context.get("redirect_uri") or "").hostname
        return context


def decode_header(value):
    """Names that do not fit in a header are sent as =?base64?...?=."""
    if value and value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            return None
    return value


@method_decorator(
    [
        csrf_exempt,
        protected_resource_metadata(
            scopes=["landolfio"],
            validator_cls=ActiveUserValidator,
            resource_metadata_url=(
                f"{settings.BASE_URL}/.well-known/oauth-protected-resource/mcp"
            ),
        ),
    ],
    name="dispatch",
)
class McpView(View):
    http_method_names = ["post"]

    def post(self, request):
        message_id = None
        try:
            message = self.parse(request.body)
            message_id = message.get("id")
            if message_id is None:
                return HttpResponse(status=202)
            result = self.handle(message["method"], message.get("params") or {})
        except McpError as e:
            return self.respond(message_id, status=e.status, error=e.error)
        except Exception:
            logger.exception("Failed to handle an MCP request")
            error = {"code": INTERNAL_ERROR, "message": "Internal error"}
            return self.respond(message_id, status=500, error=error)
        return self.respond(message_id, result=result)

    def respond(self, message_id, status=200, **content):
        message = {"jsonrpc": "2.0", "id": message_id, **content}
        if message_id is None:
            del message["id"]
        return JsonResponse(message, status=status)

    def parse(self, body):
        try:
            message = json.loads(body)
        except ValueError as e:
            raise McpError(PARSE_ERROR, "Parse error") from e
        if (
            not isinstance(message, dict)
            or not isinstance(message.get("method"), str)
            or not isinstance(message.get("params") or {}, dict)
        ):
            raise McpError(INVALID_REQUEST, "Invalid request")
        return message

    def handle(self, method, params):
        is_modern = self.check_version(method, params)
        handlers = {"tools/list": self.list_tools, "tools/call": self.call_tool}
        if is_modern:
            handlers["server/discover"] = self.discover
        else:
            handlers |= {"initialize": self.initialize, "ping": lambda params: {}}
        if method not in handlers:
            raise McpError(
                METHOD_NOT_FOUND, "Method not found", status=404 if is_modern else 200
            )
        result = handlers[method](params)
        if is_modern:
            result |= {
                "resultType": "complete",
                "_meta": {f"{META_PREFIX}serverInfo": SERVER_INFO},
            }
            if method != "tools/call":
                result |= {"ttlMs": 300_000, "cacheScope": "private"}
        return result

    def check_version(self, method, params):
        """Whether the request uses the modern protocol. Raises an error if it is wrong."""
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        header = self.request.headers.get("MCP-Protocol-Version")
        version = meta.get(f"{META_PREFIX}protocolVersion")
        if version is None and (header is None or header in LEGACY_VERSIONS):
            return False
        requested = version or header
        if requested != MODERN_VERSION:
            raise McpError(
                UNSUPPORTED_VERSION,
                "Unsupported protocol version",
                data={
                    "supported": [MODERN_VERSION, *LEGACY_VERSIONS],
                    "requested": requested,
                },
            )
        if version is None or f"{META_PREFIX}clientCapabilities" not in meta:
            raise McpError(INVALID_PARAMS, "Missing protocol fields in _meta")
        expected = {"MCP-Protocol-Version": version, "Mcp-Method": method}
        if method == "tools/call":
            expected["Mcp-Name"] = params.get("name")
        for name, value in expected.items():
            if decode_header(self.request.headers.get(name)) != value:
                raise McpError(HEADER_MISMATCH, f"Header mismatch: {name}")
        return True

    def initialize(self, params):
        version = params.get("protocolVersion")
        return {
            "protocolVersion": (
                version if version in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
            ),
            "capabilities": CAPABILITIES,
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        }

    def discover(self, params):
        return {
            "supportedVersions": [MODERN_VERSION, *LEGACY_VERSIONS],
            "capabilities": CAPABILITIES,
            "instructions": INSTRUCTIONS,
        }

    def list_tools(self, params):
        return {"tools": [tool.definition for tool in TOOLS.values()]}

    def call_tool(self, params):
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOLS:
            raise McpError(INVALID_PARAMS, f"Unknown tool: {name}")
        user = self.request.resource_owner
        logger.info("%s uses the tool %s", user, name)
        try:
            content = call_tool(name, params.get("arguments") or {}, user)
        except ToolError as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        return {"content": content, "isError": False}
