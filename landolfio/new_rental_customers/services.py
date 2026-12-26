from django.utils import timezone
from django.utils.dateparse import parse_date


def create_draft_agreement(obj):
    """Create a draft agreement for the customer."""
    pass


def get_initial_rental(params):
    """What is already filled in for the customer, by the link that we sent them."""
    try:
        received = parse_date(params.get("date", ""))
    except ValueError:
        received = None
    return {
        "instrument_numbers": params.get("instruments", "")[:200],
        "date_received": received or timezone.localdate(),
    }
