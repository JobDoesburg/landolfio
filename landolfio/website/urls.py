from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic.base import RedirectView
from django.views.i18n import set_language
from django_drf_filepond import urls as filepond_urls
from django_otp_webauthn.views import (
    BeginCredentialAuthenticationView,
    CompleteCredentialAuthenticationView,
)

from website import views

urlpatterns = [
    path("favicon.ico", views.favicon, name="favicon"),
    path("admin/", admin.site.urls),
    path("accounts/", include("django.contrib.auth.urls")),
    path("accounts/passkeys/", views.PasskeyListView.as_view(), name="passkeys"),
    path(
        "accounts/passkeys/<int:pk>/delete/",
        views.PasskeyDeleteView.as_view(),
        name="passkey_delete",
    ),
    path(
        "accounts/passkeys/add/begin/",
        views.PasskeyBeginRegistrationView.as_view(),
        name="passkey_add_begin",
    ),
    path(
        "accounts/passkeys/add/complete/",
        views.PasskeyCompleteRegistrationView.as_view(),
        name="passkey_add_complete",
    ),
    path(
        "accounts/passkeys/login/begin/",
        BeginCredentialAuthenticationView.as_view(),
        name="passkey_login_begin",
    ),
    path(
        "accounts/passkeys/login/complete/",
        CompleteCredentialAuthenticationView.as_view(),
        name="passkey_login_complete",
    ),
    path("moneybird/", include("moneybird.webhooks.urls")),
    path(
        "fp/",
        include([p for p in filepond_urls.urlpatterns if p.name != "fetch"]),
    ),
    path("scan/", include("scantags.urls")),
    path("new/", include("inventory_frontend.urls")),
    path("", include("mcp_server.urls")),
    path("assistant/", include("assistant.urls")),
    path("admin/", RedirectView.as_view(url="/admin/"), name="admin"),
    path("", RedirectView.as_view(url="/new/"), name="home"),
]
urlpatterns += (path("customer/language/", set_language, name="set_language"),)
urlpatterns += (path("customer/", include("new_customers.urls")),)
urlpatterns += (path("customer/rental/", include("new_rental_customers.urls")),)

if settings.DEBUG:
    import debug_toolbar

    urlpatterns += [path("__debug__/", include(debug_toolbar.urls))]
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
else:
    # In production, use protected media serving (though we use S3 for media files, so this is not strictly necessary)
    urlpatterns += [re_path(r"^media/", views.protected_ask_reverse_proxy)]
