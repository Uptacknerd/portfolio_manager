"""Énumération des plateformes associées à des paquets d'API."""

from __future__ import annotations

import importlib.util
from enum import Enum


class SupportedPlatform(Enum):
    """Plateformes de trading prises en charge par une librairie d'API."""

    DEGIRO = (
        "DEGIRO",
        "Degiro",
        "Plateforme de trading - Actions, ETF, Obligations",
        "degiro_api",
    )
    BOURSE_DIRECT = (
        "BOURSE_DIRECT",
        "Bourse Direct",
        "Plateforme de trading française - Actions",
        "boursedirect_api",
    )
    ETORO = (
        "ETORO",
        "eToro",
        "Plateforme sociale de trading - Actions, ETF, Crypto (clés API)",
        "etoro_api",
    )

    def __init__(
        self,
        code: str,
        display_name: str,
        description: str,
        api_module: str,
    ) -> None:
        self.code = code
        self.display_name = display_name
        self.description = description
        self.api_module = api_module

    @property
    def is_available(self) -> bool:
        """Indique si le paquet d'API de cette plateforme est installé."""
        try:
            return importlib.util.find_spec(self.api_module) is not None
        except (ImportError, ValueError):
            return False

    @classmethod
    def available(cls) -> tuple[SupportedPlatform, ...]:
        """Retourne les plateformes dont le paquet d'API est installé."""
        return tuple(platform for platform in cls if platform.is_available)


