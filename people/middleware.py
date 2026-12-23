import zoneinfo

from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone


class SchoolMiddleware:
    """Show times on the school's clock, and hold people at the password page until they set their own."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if not user.is_authenticated:
            return self.get_response(request)
        if user.must_change_password:
            allowed = {reverse("password_change"), reverse("logout")}
            if request.path not in allowed:
                return redirect("password_change")
        zone = user.school.timezone if user.school_id else "UTC"
        with timezone.override(zoneinfo.ZoneInfo(zone)):
            return self.get_response(request)
