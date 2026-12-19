"""eToro Public API client conforming to connectors-contract."""

from .client import EtoroClient
from .exceptions import (
    EtoroAuthError,
    EtoroDataError,
    EtoroError,
    EtoroHTTPError,
    EtoroRateLimitError,
    EtoroStateError,
)

__all__ = [
    "EtoroAuthError",
    "EtoroClient",
    "EtoroDataError",
    "EtoroError",
    "EtoroHTTPError",
    "EtoroRateLimitError",
    "EtoroStateError",
]

__version__ = "0.1.0"