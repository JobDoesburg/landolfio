"""The settings common to both development and production."""

import os
from pathlib import Path

from django.utils.translation import gettext_lazy

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Application definition

INSTALLED_APPS = [
    "website",
    "website.admin_config.LandolfioAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sites",
    "django_countries",
    "django_easy_admin_object_actions",
    "localflavor",
    "admin_numeric_filter",
    "autocompletefilter",
    "django_drf_filepond",
    "storages",
    "django_tasks",
    "django_tasks_db",
    "django_scheduled_tasks",
    "django_otp",
    "django_otp_webauthn",
    "ninox_import",
    "accounting",
    "inventory",
    "moneybird",
    "auditlog",
    "audit",
    "scantags",
    "tickets",
    "django_bootstrap5",
    "django_htmx",
    "new_customers",
    "new_rental_customers",
    "inventory_frontend",
    "mcp_server",
    "assistant",
    "oauth2_provider",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "audit.middleware.CurrentRequestMiddleware",
]

ROOT_URLCONF = "website.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "inventory_frontend.context_processors.customer_mode",
                "inventory_frontend.context_processors.trial_features",
                "assistant.context_processors.assistant",
            ],
        },
    },
]

WSGI_APPLICATION = "website.wsgi.application"

# Password validation
# https://docs.djangoproject.com/en/4.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation"
        ".UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Internationalization
# https://docs.djangoproject.com/en/4.0/topics/i18n/

LANGUAGE_CODE = "nl"

TIME_ZONE = "Europe/Amsterdam"

USE_I18N = True

USE_L10N = True

USE_THOUSAND_SEPARATOR = True

# Number formatting
THOUSAND_SEPARATOR = "."
DECIMAL_SEPARATOR = ","

USE_TZ = True

LANGUAGES = (
    ("nl", gettext_lazy("Dutch")),
    ("en", gettext_lazy("English")),
    ("de", gettext_lazy("German")),
)

# Only customers choose a language, which may not change Landolfio itself
LANGUAGE_COOKIE_PATH = "/customer/"

LOCALE_PATHS = [BASE_DIR / "locale/"]

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/4.0/howto/static-files/

STATIC_URL = "static/"

STATIC_ROOT = BASE_DIR / "static"

MEDIA_ROOT = BASE_DIR / "media"

MEDIA_URL = "media/"

# Default primary key field type
# https://docs.djangoproject.com/en/4.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Moneybird resources to syncronize
MONEYBIRD_ADMINISTRATION_ID = int(os.environ.get("MONEYBIRD_ADMINISTRATION_ID", 0))
MONEYBIRD_API_KEY = os.environ.get("MONEYBIRD_API_KEY")
MONEYBIRD_RESOURCE_TYPES = [
    "accounting.models.contact.ContactResourceType",
    "accounting.models.subscription.SubscriptionResourceType",
    "inventory.resource_types.AssetResourceType",
]
MONEYBIRD_WEBHOOK_EVENTS = [
    "contact",
    "subscription",
    "company_assets_asset_created",
    "company_assets_asset_updated",
    "company_assets_asset_destroyed",
    "company_assets_disposal",
    "company_assets_source",
    "company_assets_value_changes",
    "company_assets_value_change_plan",
]
MONEYBIRD_WEBHOOK_ID = os.environ.get("MONEYBIRD_WEBHOOK_ID")
MONEYBIRD_WEBHOOK_TOKEN = os.environ.get("MONEYBIRD_WEBHOOK_TOKEN")

MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID = os.environ.get(
    "MONEYBIRD_MARGIN_ASSETS_LEDGER_ACCOUNT_ID"
)
MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID = os.environ.get(
    "MONEYBIRD_NOT_MARGIN_ASSETS_LEDGER_ACCOUNT_ID"
)

TRIAL_FEATURES = os.environ.get("TRIAL_FEATURES", "purchase,sale").split(",")

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY") or None
ANTHROPIC_BASE_URL = (
    os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com"
)
ASSISTANT_ENABLED = ANTHROPIC_API_KEY is not None
ASSISTANT_MODEL = os.environ.get("ASSISTANT_MODEL") or "claude-opus-5-6"
ASSISTANT_EFFORT = os.environ.get("ASSISTANT_EFFORT") or "medium"
# Whether a ticket is added for each new problem, or only when somebody chooses to
ASSISTANT_AUTOMATIC_TICKETS = os.environ.get("ASSISTANT_AUTOMATIC_TICKETS") == "True"

# Django Tasks configuration
TASKS = {
    "default": {
        "BACKEND": "django_tasks_db.DatabaseBackend",
        "OPTIONS": {},
    }
}

NINOX_API_TOKEN = os.environ.get("NINOX_API_TOKEN")
NINOX_TEAM_ID = os.environ.get("NINOX_TEAM_ID")
NINOX_DATABASE_ID = os.environ.get("NINOX_DATABASE_ID")

AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID")
AWS_SECRET_ACCESS_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY")
AWS_STORAGE_BUCKET_NAME = os.environ.get("AWS_STORAGE_BUCKET_NAME")
AWS_S3_REGION_NAME = os.environ.get("AWS_S3_REGION_NAME")
AWS_S3_ENDPOINT_URL = os.environ.get("AWS_S3_ENDPOINT_URL") or None
AWS_S3_SIGNATURE_VERSION = "s3v4"
AWS_S3_FILE_OVERWRITE = False
if AWS_STORAGE_BUCKET_NAME is not None:
    # Configure S3 storage for Django 5.0+
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    DJANGO_DRF_FILEPOND_STORAGES_BACKEND = "storages.backends.s3boto3.S3Boto3Storage"
else:
    # Use local file storage
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    DJANGO_DRF_FILEPOND_STORAGES_BACKEND = "django.core.files.storage.FileSystemStorage"
    DJANGO_DRF_FILEPOND_FILE_STORE_PATH = os.path.join(MEDIA_ROOT, "stored_uploads")

DJANGO_DRF_FILEPOND_UPLOAD_TMP = os.path.join(MEDIA_ROOT, "filepond-temp-uploads")
DJANGO_DRF_FILEPOND_PERMISSION_CLASSES = {
    endpoint: ["rest_framework.permissions.IsAuthenticated"]
    for endpoint in (
        "GET_FETCH",
        "GET_LOAD",
        "POST_PROCESS",
        "GET_RESTORE",
        "DELETE_REVERT",
        "PATCH_PATCH",
    )
}

NOTIFICATION_EMAIL = os.environ.get("NOTIFICATION_EMAIL", "contact@vofdoesburg.nl")

AUDITLOG_DISABLE_ON_RAW_SAVE = True
AUDITLOG_CHANGE_DISPLAY_TRUNCATE_LENGTH = -1

SITE_ID = 1

# Authentication settings
LOGIN_REDIRECT_URL = "inventory_frontend:dashboard"

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "django_otp_webauthn.backends.WebAuthnBackend",
]

OTP_WEBAUTHN_RP_NAME = "Landolfio"
OTP_WEBAUTHN_RP_ID_CALLABLE = "website.passkeys.relying_party_id"
OTP_WEBAUTHN_HELPER_CLASS = "website.passkeys.PasskeyHelper"

# Apps such as Claude that get access to the MCP server on behalf of a user
OAUTH2_PROVIDER = {
    "SCOPES": {
        "landolfio": gettext_lazy(
            "View, add and change instruments and tickets, also on Moneybird"
        )
    },
    "ACCESS_TOKEN_EXPIRE_SECONDS": 60 * 60,
    "REFRESH_TOKEN_EXPIRE_SECONDS": 90 * 24 * 60 * 60,
    "REFRESH_TOKEN_GRACE_PERIOD_SECONDS": 2 * 60,
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    "ALLOW_LOCALHOST_LOOPBACK": True,
    "CIMD_ENABLED": True,
    "CIMD_ALLOWED_HOSTS": ["claude.ai"],
    "CIMD_REGISTRATION_PERMISSION_CLASSES": [
        "oauth2_provider.cimd.HostAllowlistCIMDPermission"
    ],
    "CIMD_METADATA_FETCHER": "mcp_server.oauth.ClientMetadataFetcher",
    "OAUTH2_RESPONSE_TYPES_SUPPORTED": ["code"],
    "OAUTH2_GRANT_TYPES_SUPPORTED": ["authorization_code", "refresh_token"],
    "OAUTH2_TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED": ["none"],
    "OAUTH2_PROTECTED_RESOURCE_NAME": "Landolfio",
    "RESOURCE_SERVER_TOKEN_RESOURCE_VALIDATOR": "mcp_server.oauth.is_for_mcp_server",
    "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
    "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_ACCESS_TOKEN_TRANSPORT": True,
    "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
    "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
}


def set_oauth_urls(base_url):
    """Use the public URL, because the proxy does not tell that it uses HTTPS."""
    OAUTH2_PROVIDER["OIDC_ISS_ENDPOINT"] = base_url
    OAUTH2_PROVIDER["OAUTH2_PROTECTED_RESOURCE_IDENTIFIER"] = f"{base_url}/mcp"
