from django.conf import settings

CUSTOMER_MODE_COOKIE = "customer_mode"


def is_customer_mode(request):
    return request.COOKIES.get(CUSTOMER_MODE_COOKIE) == "true"


def customer_mode(request):
    return {"customer_mode": is_customer_mode(request)}


def trial_features(_request):
    """The features that people can only try out, such as purchases."""
    return {"trial_features": settings.TRIAL_FEATURES}
