import logging

from django.utils.module_loading import import_string

from moneybird.administration import Administration, get_moneybird_administration
from moneybird.settings import settings


class MoneybirdResourceType:
    """
    How to keep a copy of something on Moneybird.

    Moneybird is always right: whatever comes from there replaces what we have.
    """

    entity_type = None
    api_path = None
    model = None

    @classmethod
    def get_model_kwargs(cls, data):
        raise NotImplementedError

    @classmethod
    def save_from_moneybird(cls, data):
        """Make our copy the same as on Moneybird."""
        values = cls.get_model_kwargs(data)
        obj, created = cls.model.objects.get_or_create(
            moneybird_id=int(data["id"]), defaults=values
        )
        if not created:
            changed = [name for name in values if getattr(obj, name) != values[name]]
            for name in changed:
                setattr(obj, name, values[name])
            if changed:
                obj.save(update_fields=changed)
        return obj

    @classmethod
    def fetch(cls, moneybird_id):
        administration = get_moneybird_administration()
        return cls.save_from_moneybird(
            administration.get(f"{cls.api_path}/{moneybird_id}")
        )

    @classmethod
    def get_or_fetch(cls, moneybird_id):
        if not moneybird_id:
            return None
        obj = cls.model.objects.filter(moneybird_id=moneybird_id).first()
        if obj is not None:
            return obj
        try:
            return cls.fetch(moneybird_id)
        except Administration.NotFound:
            return None

    @classmethod
    def delete_from_moneybird(cls, moneybird_id):
        """Process that something is gone on Moneybird."""
        cls.model.objects.filter(moneybird_id=moneybird_id).delete()

    @classmethod
    def process_webhook_event(cls, moneybird_id, data, event):
        logging.info(f"Processing {event} for {cls.entity_type} {moneybird_id}")
        if not data:
            return cls.delete_from_moneybird(moneybird_id)
        return cls.save_from_moneybird(data)


def get_moneybird_resource_type_for_entity(entity_type):
    for path in settings.MONEYBIRD_RESOURCE_TYPES:
        resource_type = import_string(path)
        if resource_type.entity_type == entity_type:
            return resource_type
    return None
