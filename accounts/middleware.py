"""Redirect authenticated non-staff users away from Django Admin login."""

import math

from django.conf import settings
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.utils import timezone

from accounts.setup_state import is_setup_needed


SESSION_LAST_ACTIVITY_KEY = "_session_last_activity"


class SessionInactivityMiddleware:
    """Expire authenticated sessions after a period without requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            now = timezone.now().timestamp()
            last_activity = request.session.get(SESSION_LAST_ACTIVITY_KEY)

            if last_activity is None:
                request.session[SESSION_LAST_ACTIVITY_KEY] = now
            else:
                try:
                    inactive_seconds = now - float(last_activity)
                except (OverflowError, TypeError, ValueError):
                    inactive_seconds = math.inf

                if (
                    not math.isfinite(inactive_seconds)
                    or inactive_seconds < 0
                    or inactive_seconds >= settings.SESSION_INACTIVITY_TIMEOUT_SECONDS
                ):
                    logout(request)
                else:
                    request.session[SESSION_LAST_ACTIVITY_KEY] = now

        return self.get_response(request)


class RedirectNonStaffFromAdminLoginMiddleware:
    """Send signed-in regular users to their trading accounts page."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.path_info == "/admin/login/"
            and request.user.is_authenticated
            and not request.user.is_staff
        ):
            return redirect("trading_accounts:account_list")
        return self.get_response(request)


class SetupWizardMiddleware:
    """Redirige toute requête vers le tunnel de configuration tant que l'installation n'est pas terminée."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path_info.startswith("/setup/") and is_setup_needed():
            return redirect("setup_wizard")
        return self.get_response(request)
