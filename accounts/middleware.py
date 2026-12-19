"""Redirect authenticated non-staff users away from Django Admin login."""

from django.shortcuts import redirect

from accounts.setup_state import is_setup_needed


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
