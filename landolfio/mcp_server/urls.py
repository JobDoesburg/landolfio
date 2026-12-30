from django.urls import include, path
from oauth2_provider import views
from oauth2_provider.urls import metadata_urlpatterns

from mcp_server.views import AuthorizationView, McpView

oauth_urlpatterns = [
    *metadata_urlpatterns,
    path("oauth/authorize/", AuthorizationView.as_view(), name="authorize"),
    path("oauth/token/", views.TokenView.as_view(), name="token"),
    path("oauth/revoke/", views.RevokeTokenView.as_view(), name="revoke-token"),
    path(
        "accounts/apps/",
        views.AuthorizedTokensListView.as_view(),
        name="authorized-token-list",
    ),
    path(
        "accounts/apps/<int:pk>/delete/",
        views.AuthorizedTokenDeleteView.as_view(http_method_names=["post"]),
        name="authorized-token-delete",
    ),
]

urlpatterns = [
    path("mcp", McpView.as_view(), name="mcp"),
    path("", include((oauth_urlpatterns, "oauth2_provider"))),
]
