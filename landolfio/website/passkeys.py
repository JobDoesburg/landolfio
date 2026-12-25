from django.utils.translation import gettext_lazy as _
from django_otp_webauthn.exceptions import OTPWebAuthnApiError
from django_otp_webauthn.helpers import WebAuthnHelper
from webauthn.helpers.structs import UserVerificationRequirement

PROVIDERS = {
    "fbfc3007-154e-4ecc-8c0b-6e020557d7bd": _("Apple (iPhone, iPad or Mac)"),
    "ea9b8d66-4d01-1d21-3ce4-b6b48cb575d4": _("Google (Android or Chrome)"),
    "adce0002-35bc-c60a-648b-0b25f1f05503": _("Chrome on Mac"),
    "08987058-cadc-4b81-b6e1-30de50dcbe96": "Windows Hello",
    "9ddd1817-af5a-4672-a2b9-3e3dd95000a9": "Windows Hello",
    "6028b017-b1d4-4c02-b4b3-afcdafc96bb2": "Windows Hello",
    "53414d53-554e-4700-0000-000000000000": "Samsung Pass",
    "bada5566-a7aa-401f-bd96-45619a55120d": "1Password",
    "d548826e-79b4-db40-a3d8-11116f7e8349": "Bitwarden",
}


class IncorrectPassword(OTPWebAuthnApiError):
    status_code = 403
    default_detail = _("This password is not correct.")
    default_code = "incorrect_password"


def relying_party_id(request):
    """Passkeys belong to the host they are made on, and there are multiple hosts."""
    return request.get_host().rsplit(":", 1)[0]


class PasskeyHelper(WebAuthnHelper):
    """Require a fingerprint, face or PIN, as logging in with a passkey does too."""

    def get_generate_registration_options_kwargs(self, *, user):
        options = super().get_generate_registration_options_kwargs(user=user)
        options["authenticator_selection"].user_verification = (
            UserVerificationRequirement.REQUIRED
        )
        return options
