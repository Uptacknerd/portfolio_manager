"""Tests for the eToro exception hierarchy and contract roots."""

import connectors_contract
from connectors_contract.exceptions import (
    AuthenticationError,
    ConnectorDataError,
    ConnectorError,
    ConnectorHTTPError,
)

from etoro_api.exceptions import (
    EtoroAuthError,
    EtoroDataError,
    EtoroError,
    EtoroHTTPError,
    EtoroRateLimitError,
    EtoroStateError,
)


def test_hierarchy_roots_on_contract():
    assert issubclass(EtoroError, ConnectorError)
    assert issubclass(EtoroAuthError, AuthenticationError)
    assert issubclass(EtoroDataError, ConnectorDataError)
    assert issubclass(EtoroHTTPError, ConnectorHTTPError)
    assert issubclass(EtoroRateLimitError, ConnectorHTTPError)
    assert issubclass(EtoroStateError, ConnectorError)


def test_rate_limit_error_carries_retry_after():
    err = EtoroRateLimitError("slow down", retry_after=12.5)
    assert err.retry_after == 12.5
    assert err.status_code == 429


def test_http_error_carries_status_code():
    err = EtoroHTTPError("boom", status_code=500)
    assert err.status_code == 500