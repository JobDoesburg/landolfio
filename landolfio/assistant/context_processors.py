from django.conf import settings

from inventory_frontend.context_processors import is_customer_mode

PERMISSION = "assistant.use_assistant"


def assistant(request):
    user = getattr(request, "user", None)
    return {
        "assistant_enabled": settings.ASSISTANT_ENABLED
        and user is not None
        and not is_customer_mode(request)
        and user.has_perm(PERMISSION)
    }
