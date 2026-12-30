from contextvars import ContextVar
from uuid import uuid4

current_request = ContextVar("current_request", default=None)


class CurrentRequestMiddleware:
    """Remember the request, so that the change log knows who changes something."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.log_id = str(uuid4())
        token = current_request.set(request)
        try:
            return self.get_response(request)
        finally:
            current_request.reset(token)
