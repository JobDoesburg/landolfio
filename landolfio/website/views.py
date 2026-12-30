from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.templatetags.static import static
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from django.views.generic import DeleteView, ListView
from django_otp_webauthn.models import WebAuthnCredential
from django_otp_webauthn.views import (
    BeginCredentialRegistrationView,
    CompleteCredentialRegistrationView,
)

from website.passkeys import PROVIDERS, IncorrectPassword


def favicon(request: HttpRequest):
    return redirect(static("img/favicon/favicon.ico"))


@login_required
def protected_ask_reverse_proxy(request: HttpRequest):
    """
    If the user is authenticated, ask the reverse proxy to serve the requested file.

    If the user is not authenticated, then redirect to the login page.

    This is done through the X-Accel-Redirect header.

    """
    # Ask the reverse proxy to serve the requested file.
    response = HttpResponse(status=200, content_type="")
    response.headers["X-Accel-Redirect"] = request.path
    return response


class PasskeyMixin(LoginRequiredMixin):
    def get_queryset(self):
        return WebAuthnCredential.objects.filter(user=self.request.user)


class PasskeyListView(PasskeyMixin, ListView):
    template_name = "registration/passkeys.html"
    context_object_name = "passkeys"
    ordering = "-created_at"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for passkey in context["passkeys"]:
            passkey.provider = PROVIDERS.get(passkey.aaguid, "Passkey")
        return context


class PasskeyDeleteView(PasskeyMixin, DeleteView):
    http_method_names = ["post"]
    success_url = reverse_lazy("passkeys")

    def form_valid(self, form):
        messages.success(self.request, _("The passkey is removed."))
        return super().form_valid(form)


class PasskeyRegistrationMixin:
    """Ask for the password instead of an existing passkey.

    A password is enough to log in, so asking for an existing passkey adds no
    protection. It would only keep people from adding a second device.
    """

    def user_is_mfa_enrolled(self, user):
        return False


class PasskeyBeginRegistrationView(
    PasskeyRegistrationMixin, BeginCredentialRegistrationView
):
    def post(self, *args, **kwargs):
        password = self.request.POST.get("password", "")
        if not self.request.user.check_password(password):
            raise IncorrectPassword()
        return super().post(*args, **kwargs)


class PasskeyCompleteRegistrationView(
    PasskeyRegistrationMixin, CompleteCredentialRegistrationView
):
    def post(self, *args, **kwargs):
        response = super().post(*args, **kwargs)
        messages.success(
            self.request, _("The passkey is added. You can log in with it from now on.")
        )
        return response
