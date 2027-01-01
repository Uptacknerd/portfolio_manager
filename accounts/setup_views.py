"""Tunnel de configuration initiale (premier lancement) : migrations, compte admin, plateformes."""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.shortcuts import redirect, render
from django.views import View

from accounts.setup_state import is_setup_needed
from setup_platforms import SupportedPlatform

SETUP_SESSION_KEY = "_setup_wizard"


def _pending_migrations() -> list[str]:
    """Liste les migrations non encore appliquées (vide si la base est absente ou à jour)."""
    try:
        executor = MigrationExecutor(connection)
        targets = executor.loader.graph.leaf_nodes()
        plan = executor.migration_plan(executor.loader.graph.forwards_plan(targets))
    except Exception:  # noqa: BLE001 - setup must work when database is unavailable
        return []
    return [f"{app_label}.{name}" for app_label, name in (migration.name for migration, _ in plan)]


def _migrations_applied() -> bool:
    return not _pending_migrations()


def _platforms_status() -> list[dict]:
    return [
        {
            "code": platform.code,
            "display_name": platform.display_name,
            "description": platform.description,
            "available": platform.is_available,
        }
        for platform in SupportedPlatform
    ]


class SetupWizardView(View):
    """Tunnel en 3 étapes : migrations, compte administrateur, plateformes."""

    template_name = "accounts/setup_wizard.html"

    def dispatch(self, request, *args, **kwargs):
        # Un tunnel déjà entamé (session en cours) doit pouvoir se terminer
        # même si la condition de départ n'est plus vraie.
        in_progress = SETUP_SESSION_KEY in request.session
        if not in_progress and not is_setup_needed():
            return redirect("trading_accounts:account_list")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        step = request.session.get(SETUP_SESSION_KEY, {}).get("step", 1)
        return self._render(request, step)

    def post(self, request):
        action = request.POST.get("action")
        state = request.session.get(SETUP_SESSION_KEY, {})
        step = state.get("step", 1)

        if action == "migrate" and step == 1:
            return self._run_migrations(request)
        if action == "create_admin" and step == 2:
            return self._create_admin(request)
        if action == "finish" and step == 3:
            return self._finish(request)
        return self._render(request, step, status={"error": "Action inconnue."})

    # -- Étapes ---------------------------------------------------------

    def _run_migrations(self, request):
        from django.core.management import call_command

        try:
            # Toutes les migrations (dont auth et sessions) doivent être
            # appliquées : la session de l'étape suivante en dépend.
            call_command("migrate", interactive=False)
        except Exception as exc:  # noqa: BLE001 - setup reports environment failures
            return self._render(
                request,
                1,
                status={"error": f"Échec des migrations : {exc}"},
            )
        request.session[SETUP_SESSION_KEY] = {"step": 2}
        return self._render(request, 2)

    def _create_admin(self, request):
        username = request.POST.get("username", "").strip()
        email = request.POST.get("email", "").strip()
        password = request.POST.get("password", "")
        password_confirm = request.POST.get("password_confirm", "")

        errors = []
        if not username:
            errors.append("L'identifiant est obligatoire.")
        if password != password_confirm:
            errors.append("Les mots de passe ne correspondent pas.")
        if len(password) < 8:
            errors.append("Le mot de passe doit contenir au moins 8 caractères.")

        User = get_user_model()
        if not errors and User.objects.filter(username=username).exists():
            errors.append("Cet identifiant existe déjà.")

        if errors:
            return self._render(
                request,
                2,
                status={"error": " ".join(errors)},
                form_data={"username": username, "email": email},
            )

        User.objects.create_superuser(username=username, email=email, password=password)
        request.session[SETUP_SESSION_KEY] = {"step": 3}
        return self._render(request, 3)

    def _finish(self, request):
        request.session.pop(SETUP_SESSION_KEY, None)
        messages.success(request, "Configuration terminée. Bienvenue !")
        return redirect("login")

    # -- Rendu ----------------------------------------------------------

    def _render(self, request, step, status=None, form_data=None):
        return render(
            request,
            self.template_name,
            {
                "step": step,
                "migrations_applied": _migrations_applied(),
                "platforms": _platforms_status(),
                "status": status or {},
                "form_data": form_data or {},
            },
        )