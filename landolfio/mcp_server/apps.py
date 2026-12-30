from django.apps import AppConfig


class McpServerConfig(AppConfig):
    name = "mcp_server"

    def ready(self):
        from mcp_server import tasks  # noqa: F401
