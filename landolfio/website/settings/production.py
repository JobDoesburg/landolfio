"""
The production settings.

These settings are to be used in deployment.
Also see https://docs.djangoproject.com/en/4.0/howto/deployment/checklist/.
"""

import logging
import os

from .common import *  # pylint: disable=wildcard-import,unused-wildcard-import

SENTRY_DSN = os.environ.get("SENTRY_DSN", None)

if SENTRY_DSN:
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import (
        LoggingIntegration,
        ignore_logger,
        ignore_logger_for_events,
    )

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[
            DjangoIntegration(),
            LoggingIntegration(level=None, event_level=logging.ERROR),
        ],
        data_collection={"http_bodies": [], "stack_frame_variables": False},
        environment="production",
        traces_sample_rate=1.0,
        profile_session_sample_rate=1.0,
        profile_lifecycle="trace",
    )
    ignore_logger("mcp_server.changes")
    ignore_logger_for_events("mcp_server.changes")

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get("LANDOLFIO_SECRET_KEY")

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = False

ALLOWED_HOSTS = os.environ.get("LANDOLFIO_ALLOWED_HOSTS", "").split(",")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB"),
        "USER": os.environ.get("POSTGRES_USER"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD"),
        "HOST": os.environ.get("POSTGRES_HOST"),
        "PORT": os.environ.get("POSTGRES_PORT"),
        # Keep DB connections warm so we don't re-resolve `database` DNS
        # and re-handshake Postgres on every request. Health-checks the
        # cached connection cheaply before reuse, so a stale socket from
        # a Postgres restart drops cleanly instead of erroring out.
        "CONN_MAX_AGE": 600,
        "CONN_HEALTH_CHECKS": True,
    }
}

STATIC_URL = os.environ.get("DJANGO_STATIC_URL")
MEDIA_URL = os.environ.get("DJANGO_MEDIA_URL")

STATIC_ROOT = os.environ.get("DJANGO_STATIC_ROOT")
MEDIA_ROOT = os.environ.get("DJANGO_MEDIA_ROOT")

STORAGES["staticfiles"][
    "BACKEND"
] = "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"

DJANGO_DRF_FILEPOND_UPLOAD_TMP = os.path.join(MEDIA_ROOT, "filepond-temp-uploads")
DJANGO_DRF_FILEPOND_ALLOW_EXTERNAL_UPLOAD_DIR = True

# We do this in our reverse proxy, no need to do it here
SECURE_SSL_REDIRECT = False

SESSION_COOKIE_SECURE = True

CSRF_COOKIE_SECURE = True

# see: https://docs.djangoproject.com/en/4.0/ref/settings/#csrf-trusted-origins
CSRF_TRUSTED_ORIGINS = ["https://" + host for host in ALLOWED_HOSTS]

OTP_WEBAUTHN_ALLOWED_ORIGINS = CSRF_TRUSTED_ORIGINS

MONEYBIRD_WEBHOOK_SITE_DOMAIN = "https://" + ALLOWED_HOSTS[0]
BASE_URL = MONEYBIRD_WEBHOOK_SITE_DOMAIN
set_oauth_urls(BASE_URL)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{asctime} ({levelname}) {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        "file": {
            "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
            "class": "logging.FileHandler",
            "formatter": "verbose",
            "filename": "/var/log/django.log",
        },
    },
    "root": {
        "handlers": ["console", "file"],
        "level": os.environ.get("DJANGO_LOG_LEVEL", "ERROR"),
    },
}


EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = os.environ.get("SMTP_HOST", None)
EMAIL_PORT = int(os.environ.get("SMTP_PORT", 0))
EMAIL_USE_TLS = os.environ.get("SMTP_USE_TLS", None) == "True"
EMAIL_USE_SSL = os.environ.get("SMTP_USE_SSL", None) == "True"
EMAIL_HOST_USER = os.environ.get("SMTP_USER", None)
EMAIL_HOST_PASSWORD = os.environ.get("SMTP_PASSWORD", None)

EMAIL_DEFAULT_SENDER = os.environ.get("SMTP_FROM", None)
DEFAULT_FROM_EMAIL = os.environ.get("SMTP_FROM_EMAIL", None)
SERVER_EMAIL = os.environ.get("SMTP_FROM", None)

AUTO_CREATE_ASSET_ON_MONEYBIRD = False
