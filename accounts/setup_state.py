"""Tunnel de configuration initiale : détecte une installation vierge et guide l'administrateur."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.exceptions import AppRegistryNotReady
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.utils import OperationalError


def _database_is_ready(using: str = DEFAULT_DB_ALIAS) -> bool:
    """Indique si la base de données contient déjà les tables Django."""
    try:
        return "django_migrations" in connections[using].introspection.table_names()
    except OperationalError:
        return False


def is_setup_needed(using: str = DEFAULT_DB_ALIAS) -> bool:
    """Vrai tant que l'application n'a pas été configurée (premier lancement).

    Une installation est considérée configurée dès qu'un utilisateur
    superutilisateur existe.
    """
    try:
        if not _database_is_ready(using):
            return True
        return not get_user_model().objects.filter(is_superuser=True).exists()
    except (AppRegistryNotReady, OperationalError):
        # Le projet n'est pas encore entièrement chargé (outils de gestion,
        # collectstatic...) : ne pas bloquer.
        return False