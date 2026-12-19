"""Shared fixtures and helpers for etoro_api tests."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from etoro_api import EtoroClient


def make_response(
    data: Any = None, status_code: int = 200, headers: dict | None = None
) -> MagicMock:
    """Build a fake httpx.Response-like mock."""
    response = MagicMock(spec=httpx.Response)
    response.status_code = status_code
    response.headers = headers or {}
    if data is None:
        response.content = b"<html>not json</html>"
        response.json.side_effect = ValueError("no json")
    else:
        response.content = b"{}"
        response.json.return_value = data
    return response


ME_RESPONSE = {
    "gcid": 111,
    "realCid": 222,
    "demoCid": 333,
    "username": "johndoe",
    "scopes": ["etoro-public:real:read"],
}

PNL_RESPONSE = {
    "clientPortfolio": {
        "credit": 10000.5,
        "unrealizedPnL": 251.0,
        "positions": [
            {
                "positionId": 9001,
                "instrumentId": 101,
                "isBuy": True,
                "amount": 1000.0,
                "units": 10.5,
                "openRate": 1.2345,
                "pnL": 100.25,
                "leverage": 2,
                "openDateTime": "2024-01-01T09:00:00Z",
            },
            {
                "positionId": 9002,
                "instrumentId": 202,
                "isBuy": False,
                "amount": 500.0,
                "units": 2.0,
                "openRate": 250.0,
                "pnL": -20.0,
            },
        ],
        "ordersForOpen": [],
        "orders": [],
        "mirrors": [],
    }
}

INSTRUMENTS_RESPONSE = {
    "instrumentDisplayDatas": [
        {"instrumentID": 101, "instrumentDisplayName": "Apple Inc.", "symbolFull": "AAPL"},
        {"instrumentID": 202, "instrumentDisplayName": "Gold", "symbolFull": "XAUUSD"},
    ]
}

TRADE_HISTORY_RESPONSE = {
    "items": [
        {
            "positionId": 9001,
            "orderId": 5001,
            "instrumentId": 101,
            "isBuy": True,
            "openRate": 100.0,
            "closeRate": 110.0,
            "openTimestamp": "2024-01-01T09:00:00Z",
            "closeTimestamp": "2024-01-05T12:00:00Z",
            "investment": 1000.0,
            "netProfit": 100.0,
            "fees": 2.5,
            "units": 10.0,
        },
        {
            "positionId": 9002,
            "orderId": 5002,
            "instrumentId": 202,
            "isBuy": False,
            "openRate": 50.0,
            "closeRate": 45.0,
            "openTimestamp": "2024-02-01T09:00:00Z",
            "closeTimestamp": "2024-02-03T12:00:00Z",
            "investment": 200.0,
            "netProfit": 10.0,
            "fees": 1.0,
            "units": 4.0,
        },
    ]
}

BALANCE_HISTORY_RESPONSE = {
    "balances": [
        {"date": "2024-01-02", "balance": 10100.0},
        {"date": "2024-01-01", "balance": 10000.0},
    ]
}


@pytest.fixture
def client() -> EtoroClient:
    return EtoroClient("test-api-key", "test-user-key")


@pytest.fixture
def mock_request(client: EtoroClient):
    """Patch the transport request and return (mock, client)."""
    mock = AsyncMock()
    client.session.request = mock
    return mock