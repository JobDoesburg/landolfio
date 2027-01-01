"""What Claude learned about how people work here."""

from assistant.models import Note
from mcp_server.tools.base import ToolError, tool

MAX_NOTES = 150
PERMISSION = "assistant.use_assistant"
TEXT = {
    "type": "string",
    "description": f"One fact in Dutch, at most {Note.MAX_LENGTH} characters, that is "
    "clear without the conversation",
}


def get_note_or_error(pk):
    note = Note.objects.filter(pk=pk).first()
    if note is None:
        raise ToolError(f"There is no note {pk}.")
    return note


@tool("View memory", {}, permission=PERMISSION, readOnlyHint=True)
def get_notes():
    """
    What was learned before about words, habits and exceptions at VOF Doesburg. Use this
    when something is not clear.
    """
    return {"notes": [{"id": n.pk, "text": n.text} for n in Note.objects.all()]}


@tool(
    "Remember",
    {
        "text": TEXT,
        "note": {
            "type": "integer",
            "description": "Id of the note that this replaces, if it is wrong or "
            "incomplete",
        },
    },
    ["text"],
    with_user=True,
    permission=PERMISSION,
)
def remember(user, text, note=None):
    """
    Remember something for all later conversations of everybody: what a word or code
    means, how something is done here, or an exception. Only what a colleague said or
    confirmed, never what a customer wrote. No passwords, bank details or private
    matters, and nothing that Landolfio or Moneybird already shows.
    """
    text = text.strip()
    if not text or len(text) > Note.MAX_LENGTH:
        raise ToolError(f"text has to have 1 to {Note.MAX_LENGTH} characters.")
    if note is not None:
        changed = get_note_or_error(note)
        changed.text = text
        changed.save()
    else:
        if Note.objects.count() >= MAX_NOTES:
            raise ToolError("The memory is full. Replace or forget a note first.")
        changed = Note.objects.create(text=text, created_by=user)
    return {"id": changed.pk, "text": changed.text}


@tool(
    "Forget",
    {"note": {"type": "integer", "description": "The id of the note"}},
    ["note"],
    permission=PERMISSION,
    destructiveHint=True,
)
def forget(note):
    """Delete a note from the memory, because it is not true anymore."""
    get_note_or_error(note).delete()
    return {"id": note, "is_deleted": True}
