from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic.base import RedirectView
from django_drf_filepond import urls as filepond_urls

from website import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("django.contrib.auth.urls")),
    path("moneybird/", include("moneybird.webhooks.urls")),
    path("api/accounting/", include("accounting.api.urls")),
    path(
        "fp/",
        include([p for p in filepond_urls.urlpatterns if p.name != "fetch"]),
    ),
    path("scan/", include("scantags.urls")),
    path("new/", include("inventory_frontend.urls")),
    path("admin/", RedirectView.as_view(url="/admin/"), name="admin"),
    path("", RedirectView.as_view(url="/new/"), name="home"),
]
urlpatterns += (path("customer/", include("new_customers.urls")),)
urlpatterns += (path("customer/rental/", include("new_rental_customers.urls")),)

if settings.DEBUG:
    import debug_toolbar

    urlpatterns += [path("__debug__/", include(debug_toolbar.urls))]
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
else:
    # In production, use protected media serving (though we use S3 for media files, so this is not strictly necessary)
    urlpatterns += [re_path(r"^media/", views.protected_ask_reverse_proxy)]
