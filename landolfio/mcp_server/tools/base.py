"""How functions are offered to Claude as tools."""

import base64
from dataclasses import dataclass

from mcp_server.changes import log_changes, log_refusal, log_use, to_json

JSON_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}
TOOLS = {}


class ToolError(Exception):
    """Something that Claude can solve, or has to tell the user."""


@dataclass
class Tool:
    function: callable
    definition: dict
    with_user: bool
    permission: str | None = None


@dataclass
class WithImages:
    """The result of a tool, with images in the WebP format."""

    data: dict
    images: list


def tool(
    title, properties, required=(), with_user=False, permission=None, **annotations
):
    """Offer a function to Claude, with its docstring as the description."""

    def decorator(function):
        TOOLS[function.__name__] = Tool(
            function,
            {
                "name": function.__name__,
                "title": title,
                "description": " ".join(function.__doc__.split()),
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": list(required),
                    "additionalProperties": False,
                },
                "annotations": {
                    "title": title,
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "openWorldHint": False,
                    **annotations,
                },
            },
            with_user,
            permission,
        )
        return function

    return decorator


def check_value(name, value, schema):
    """Check a value against the parts of JSON Schema that the tools use."""
    types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    is_valid = any(
        isinstance(value, JSON_TYPES[json_type])
        and (json_type == "boolean" or not isinstance(value, bool))
        for json_type in types
    )
    if not is_valid:
        raise ToolError(f"{name} has to be of type {' or '.join(types)}.")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(f"{name} has to be one of: {', '.join(schema['enum'])}.")
    if isinstance(value, list) and "items" in schema:
        for item in value:
            check_value(name, item, schema["items"])
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", ()):
            if key not in value:
                raise ToolError(f"{key} is required.")
        for key, item in value.items():
            item_schema = properties.get(key, schema["additionalProperties"])
            if not item_schema:
                raise ToolError(f"Unknown argument: {key}.")
            check_value(key, item, item_schema)


def read_current(arguments):
    """The asset or ticket that a tool is going to change, as it is now."""
    if "number" in arguments:
        return TOOLS["get_asset"].function(arguments["number"])
    if "id" in arguments:
        return TOOLS["get_ticket"].function(arguments["id"])
    return None


def check_permission(chosen, user):
    if chosen.permission and user and not user.has_perm(chosen.permission):
        raise ToolError("This user does not have permission to use this.")


def use_tool(name, arguments, user):
    """Use a tool on behalf of a user, and log what changed."""
    chosen = TOOLS[name]
    check_permission(chosen, user)
    check_value("arguments", arguments, chosen.definition["inputSchema"])
    before = None
    if not chosen.definition["annotations"]["readOnlyHint"]:
        before = read_current(arguments)
    if chosen.with_user:
        arguments = {"user": user, **arguments}
    result = chosen.function(**arguments)
    if before is not None:
        log_changes(user, name, before, result)
    return result


def call_tool(name, arguments, user):
    """Use a tool on behalf of a user, and give the content of the result."""
    log_use(user, name, arguments)
    try:
        result = use_tool(name, arguments, user)
    except ToolError as e:
        log_refusal(user, name, e)
        raise
    images = []
    if isinstance(result, WithImages):
        result, images = result.data, result.images
    return [
        {"type": "text", "text": to_json(result)},
        *(
            {
                "type": "image",
                "data": base64.b64encode(image).decode(),
                "mimeType": "image/webp",
            }
            for image in images
        ),
    ]


IDS = {"type": "array", "items": {"type": "integer"}}
DATE = {"type": "string", "description": "YYYY-MM-DD"}


def raise_form_errors(form):
    if form.is_valid():
        return
    raise ToolError(
        " ".join(
            f"{name}: {error}" if name != "__all__" else error
            for name, errors in form.errors.items()
            for error in errors
        )
    )
