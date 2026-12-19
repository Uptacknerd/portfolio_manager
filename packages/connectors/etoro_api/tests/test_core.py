"""Tests for the eToro client transport: auth headers, retries, errors."""

import uuid

import httpx
import pytest
from connectors_contract.exceptions import (
    AuthenticationError,
    ConnectorDataError,
    ConnectorHTTPError,
)

from etoro_api import EtoroClient
from etoro_api.exceptions import EtoroAuthError, EtoroStateError

from .conftest import make_response


class TestConstruction:
    def test_missing_keys_raise_auth_error(self):
        with pytest.raises(EtoroAuthError):
            EtoroClient("", "user-key")
        with pytest.raises(EtoroAuthError):
            EtoroClient("api-key", "")

    def test_invalid_environment_raises_state_error(self):
        with pytest.raises(EtoroStateError):
            EtoroClient("a", "b", environment="sandbox")

    def test_auth_headers_set(self):
        client = EtoroClient("api-key", "user-key")
        assert client.session.headers["x-api-key"] == "api-key"
        assert client.session.headers["x-user-key"] == "user-key"

    def test_authenticated_is_true_with_keys(self):
        client = EtoroClient("api-key", "user-key")
        assert client.authenticated


class TestRequestTransport:
    @pytest.mark.asyncio
    async def test_request_id_uuid_sent_per_request(self, client, mock_request):
        mock_request.return_value = make_response({"ok": True})
        await client._get("/me")
        headers = mock_request.call_args.kwargs["headers"]
        uuid.UUID(headers["x-request-id"])  # raises when invalid

    @pytest.mark.asyncio
    async def test_get_builds_v1_url(self, client, mock_request):
        mock_request.return_value = make_response({"ok": True})
        await client._get("/me")
        method, url = mock_request.call_args.args
        assert method == "GET"
        assert url == "/api/v1/me"

    @pytest.mark.asyncio
    async def test_401_maps_to_auth_error(self, client, mock_request):
        mock_request.return_value = make_response(None, status_code=401)
        with pytest.raises(AuthenticationError):
            await client._get("/me")

    @pytest.mark.asyncio
    async def test_500_maps_to_http_error(self, client, mock_request):
        mock_request.return_value = make_response(None, status_code=500)
        with pytest.raises(ConnectorHTTPError) as exc_info:
            await client._get("/me")
        assert exc_info.value.status_code == 500

    @pytest.mark.asyncio
    async def test_non_json_maps_to_data_error(self, client, mock_request):
        mock_request.return_value = make_response(None, status_code=200)
        with pytest.raises(ConnectorDataError):
            await client._get("/me")

    @pytest.mark.asyncio
    async def test_429_retries_then_succeeds(self, client, mock_request):
        mock_request.side_effect = [
            make_response(None, status_code=429, headers={"Retry-After": "0"}),
            make_response({"ok": True}),
        ]
        result = await client._get("/me")
        assert result == {"ok": True}
        assert mock_request.await_count == 2

    @pytest.mark.asyncio
    async def test_429_exhausting_retries_raises_rate_limit(
        self, client, mock_request
    ):
        from etoro_api.exceptions import EtoroRateLimitError

        client.max_retries = 1
        mock_request.return_value = make_response(
            None, status_code=429, headers={"Retry-After": "0"}
        )
        with pytest.raises(EtoroRateLimitError):
            await client._get("/me")
        assert mock_request.await_count == 2


class TestLoginNotSupported:
    @pytest.mark.asyncio
    async def test_login_raises_not_supported(self, client):
        from connectors_contract.exceptions import ConnectorNotSupportedError

        with pytest.raises(ConnectorNotSupportedError):
            await client.login("user", "pass")

    @pytest.mark.asyncio
    async def test_restore_session_raises_not_supported(self, client):
        from connectors_contract.exceptions import ConnectorNotSupportedError

        with pytest.raises(ConnectorNotSupportedError):
            await client.restore_session("user")

    @pytest.mark.asyncio
    async def test_logout_is_noop(self, client):
        await client.logout()

    @pytest.mark.asyncio
    async def test_verify_session_calls_me(self, client, mock_request):
        mock_request.return_value = make_response({"gcid": 1, "realCid": 2})
        assert await client.verify_session() is True