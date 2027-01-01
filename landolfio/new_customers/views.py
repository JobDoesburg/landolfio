import logging

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, TemplateView

from new_customers.forms import NewContactForm, NewCustomerForm
from new_customers.models import NewCustomer
from new_customers.services import (
    get_registration_key,
    send_new_customer_notification,
    send_registration_confirmation,
)
from moneybird.administration import Administration

REGISTRATION_KEY = "registration"

MONEYBIRD_CONTACT_FIELD_MAPPING = {
    "send_invoices_to_email": "email",
    "send_estimates_to_email": "email",
}


class NewCustomerRegistrationView(CreateView):
    model = NewCustomer
    form_class = NewCustomerForm
    template_name = "register-customer.html"

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)
        if "contact" in kwargs:
            return data

        # Add the contact form to the context in addition to the customer form
        if self.request.POST:
            # If the form is submitted, use the submitted data
            data["contact"] = NewContactForm(self.request.POST)
        else:
            # If the form is not submitted, use an empty form
            data["contact"] = NewContactForm()
        return data

    def form_valid(self, form):
        context = self.get_context_data()
        contact_form = context["contact"]

        # First, try to save the contact form
        if not contact_form.is_valid():
            # If the contact form is not valid, return the form with errors
            return self.form_invalid(form)

        self.contact_details = contact_form.cleaned_data
        key = get_registration_key(form, contact_form)
        form.instance.registration_key = key
        form.instance.language = get_language()
        try:
            with transaction.atomic():
                contact = contact_form.save()

                # After saving the contact, save the new customer ticket with the newly created contact
                obj = form.save()
                obj.contact = contact
                obj.changed_details = contact_form.changed_details
                obj.save()
        except IntegrityError as e:
            # Saving waits for the same form that is still being processed
            earlier = form._meta.model.objects.filter(registration_key=key).first()
            if earlier is not None:
                return self.registered(earlier, is_new=False)
            logging.error(e)
            messages.error(self.request, _("Something went wrong. Please contact us."))
            return self.form_invalid(form)
        except Administration.InvalidData as e:
            if self._add_moneybird_errors(contact_form, e):
                return self.render_to_response(
                    self.get_context_data(form=form, contact=contact_form)
                )
            logging.error(e)
            messages.error(self.request, _("Something went wrong. Please contact us."))
            return self.form_invalid(form)
        except Exception as e:
            # If something went wrong during saving, return the form with errors
            logging.error(e)
            messages.error(self.request, _("Something went wrong. Please contact us."))
            return self.form_invalid(form)

        return self.registered(obj)

    def registered(self, obj, is_new=True):
        """Notify the admin, and tell the customer what happens next."""
        try:
            # Notify the admin about the new customer
            if is_new:
                send_new_customer_notification(obj)
        except Exception as e:
            # If something went wrong during sending the email, log the error, but don't let the user know
            logging.error(e)

        mandate_url = None
        if obj.wants_sepa_mandate:
            try:
                mandate_url = obj.contact.get_payments_mandate_url()
            except Exception as e:
                logging.warning(
                    f"Could not get SEPA mandate URL (possibly demo administration): {e}"
                )

        email = self.contact_details["email"]
        confirmed = False
        try:
            confirmed = is_new and send_registration_confirmation(
                obj, self.contact_details, mandate_url
            )
        except Exception as e:
            logging.error(e)

        self.request.session[REGISTRATION_KEY] = {
            "wants_mandate": obj.wants_sepa_mandate,
            "mandate_url": mandate_url,
            "email": email if confirmed else None,
        }
        return redirect("new_customers:registered")

    @staticmethod
    def _add_moneybird_errors(contact_form, error):
        if not isinstance(error.description, dict):
            return False

        field_errors = {}
        for moneybird_field, field_messages in error.description.items():
            field = MONEYBIRD_CONTACT_FIELD_MAPPING.get(
                moneybird_field, moneybird_field
            )
            if field not in contact_form.fields:
                return False
            if isinstance(field_messages, str):
                field_messages = [field_messages]
            for message in field_messages:
                if message not in field_errors.setdefault(field, []):
                    field_errors[field].append(message)

        for field, field_messages in field_errors.items():
            for message in field_messages:
                contact_form.add_error(field, message)
        return bool(field_errors)


class RegisteredView(TemplateView):
    """Tell the customer that we received the registration, and what happens next."""

    template_name = "register-customer-success.html"

    def dispatch(self, request, *args, **kwargs):
        if REGISTRATION_KEY not in request.session:
            return redirect("new_customers:new-customer")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            **kwargs, registration=self.request.session[REGISTRATION_KEY]
        )
