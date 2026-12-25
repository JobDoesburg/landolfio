from functools import partial

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from inventory.models.attachment import Attachment
from inventory.tasks import create_attachment_thumbnail


@receiver(post_save, sender=Attachment)
def enqueue_thumbnail(instance, raw=False, **kwargs):
    if raw or instance.thumbnail or not instance.is_image:
        return
    transaction.on_commit(partial(create_attachment_thumbnail.enqueue, instance.pk))
