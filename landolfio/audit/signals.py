from auditlog.models import LogEntry
from django.db.models.signals import pre_save
from django.dispatch import receiver

from audit.middleware import current_request


def get_actor(request):
    """The user of the request, who has a token instead of a session in an app."""
    user = getattr(request, "resource_owner", None) or getattr(request, "user", None)
    return user if user is not None and user.is_authenticated else None


@receiver(pre_save, sender=LogEntry)
def add_request(instance, **kwargs):
    """
    Add to a change who made it and how.

    The user is only determined now, because an app is not known yet at the start of
    the request. The changes of one request get the same correlation ID.
    """
    request = current_request.get()
    if request is None or not instance._state.adding:
        return
    instance.actor = get_actor(request)
    instance.actor_email = instance.actor and instance.actor.email
    instance.cid = request.log_id
    instance.additional_data = {
        **(instance.additional_data or {}),
        "path": request.path,
    }
