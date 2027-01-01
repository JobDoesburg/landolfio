import logging

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date

from moneybird.administration import get_moneybird_administration

# In the name of a workflow on Moneybird with the terms for reduced liability
REDUCED_LIABILITY = "aasa"


def set_agreement_language(obj):
    """
    Let Moneybird make the rental agreement in the language of the customer.

    The language of an estimate comes from its workflow, which a contact can have a
    default for. One that somebody already chose for this contact is kept. There is a
    separate agreement for reduced liability, with AASA in the name of its workflow.
    """
    if obj.language in ("", settings.LANGUAGE_CODE):
        return
    administration = get_moneybird_administration()
    workflows = [
        workflow["id"]
        for workflow in administration.get("workflows")
        if workflow["type"] == "EstimateWorkflow"
        and workflow["active"]
        and workflow["language"] == obj.language
        and (REDUCED_LIABILITY in workflow["name"].lower())
        == obj.wants_reduced_liability
    ]
    if len(workflows) != 1:
        logging.warning(
            f"{len(workflows)} estimate workflows on Moneybird for {obj.language}, "
            f"reduced liability: {obj.wants_reduced_liability}"
        )
        return
    path = obj.contact.get_moneybird_path()
    if not administration.get(path)["estimate_workflow_id"]:
        administration.patch(path, {"contact": {"estimate_workflow_id": workflows[0]}})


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
