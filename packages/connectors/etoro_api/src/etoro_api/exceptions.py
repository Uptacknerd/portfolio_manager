"""eToro exception hierarchy.

All errors are rooted on the shared ``connectors_contract`` bases so
generic connector consumers can catch them.
"""

from connectors_contract.exceptions import (
    AuthenticationError,
    ConnectorDataError,
    ConnectorError,
    ConnectorHTTPError,
)

__all__ = [
    "EtoroError",
    "EtoroAuthError",
    "EtoroDataError",
    "EtoroHTTPError",
    "EtoroRateLimitError",
    "EtoroStateError",
]


class EtoroError(ConnectorError):
    """Base class for all eToro API errors."""


class EtoroAuthError(EtoroError, AuthenticationError):
    """Authentication with the eToro Public API failed (bad or missing keys)."""


class EtoroDataError(EtoroError, ConnectorDataError):
    """An eToro response could not be parsed or was invalid."""


class EtoroHTTPError(EtoroError, ConnectorHTTPError):
    """The eToro API returned an unexpected HTTP failure."""


class EtoroRateLimitError(EtoroHTTPError):
    """The eToro API rate limit was exceeded (HTTP 429).

    Attributes:
        retry_after: Seconds the API asked the client to wait, when the
            response carried a ``Retry-After`` header.
    """

    def __init__(
        self,
        message: str = "Rate limit exceeded",
        *,
        status_code: int | None = 429,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code)
        self.retry_after = retry_after


class EtoroStateError(EtoroError):
    """The client was used in an invalid state (missing keys, etc.)."""