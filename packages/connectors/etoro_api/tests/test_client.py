"""Tests for the eToro client portfolio/contract methods."""

from datetime import date

import pytest
from connectors_contract import (
    Account,
    BrokerConnector,
    Capabilities,
    CashBalance,
    LoginStatus,
    PortfolioValuePoint,
    Position,
    TradeSide,
    Transaction,
    TransactionKind,
)

from etoro_api import EtoroClient

from .conftest import (
    BALANCE_HISTORY_RESPONSE,
    INSTRUMENTS_RESPONSE,
    ME_RESPONSE,
    PNL_RESPONSE,
    TRADE_HISTORY_RESPONSE,
    make_response,
)


def route_mock(mock, routes):
    """Make mock_request dispatch on the URL path substring."""
    from unittest.mock import AsyncMock

    async def handler(method, url, **kwargs):
        for path, response in routes.items():
            if path in url:
                return response
        raise AssertionError(f"unexpected URL {url}")

    mock.side_effect = handler
    return mock


class TestCapabilities:
    def test_capabilities(self, client):
        caps = client.capabilities
        assert isinstance(caps, Capabilities)
        assert caps.positions is True
        assert caps.transactions is True
        assert caps.cash is True
        assert caps.portfolio_value_history is True
        assert caps.two_factor is False
        assert caps.session_persistence is False
        assert caps.multiple_accounts is False

    def test_broker_identifier(self, client):
        assert client.broker == "etoro"

    def test_conforms_to_protocol(self, client):
        assert isinstance(client, BrokerConnector)


class TestListAccounts:
    @pytest.mark.asyncio
    async def test_single_account_from_me(self, client, mock_request):
        route_mock(mock_request, {"/me": make_response(ME_RESPONSE)})
        accounts = await client.list_accounts()
        assert accounts == [
            Account(
                id="222",
                name="eToro real account (johndoe)",
                account_type="real",
                base_currency="USD",
            )
        ]

    @pytest.mark.asyncio
    async def test_demo_environment_uses_demo_cid(self, mock_request):
        client = EtoroClient("a", "b", environment="demo")
        client.session.request = mock_request
        route_mock(mock_request, {"/me": make_response(ME_RESPONSE)})
        accounts = await client.list_accounts()
        assert accounts[0].id == "333"
        assert accounts[0].account_type == "demo"


class TestListPositions:
    @pytest.mark.asyncio
    async def test_positions_mapped_with_instrument_names(
        self, client, mock_request
    ):
        route_mock(
            mock_request,
            {
                "/pnl": make_response(PNL_RESPONSE),
                "/market-data/instruments": make_response(INSTRUMENTS_RESPONSE),
            },
        )
        positions = await client.list_positions("222")
        assert len(positions) == 2
        first = positions[0]
        assert isinstance(first, Position)
        assert first.account_id == "222"
        assert first.instrument_id == "101"
        assert first.name == "Apple Inc."
        assert first.ticker == "AAPL"
        assert first.currency == "USD"
        assert first.quantity == 10.5
        assert first.current_price == 1.2345
        assert first.market_value == pytest.approx(1100.25)
        assert first.unrealized_pl == pytest.approx(100.25)

    @pytest.mark.asyncio
    async def test_positions_fallback_when_metadata_fails(
        self, client, mock_request
    ):
        async def handler(method, url, **kwargs):
            if "/pnl" in url:
                return make_response(PNL_RESPONSE)
            return make_response(None, status_code=500)

        mock_request.side_effect = handler
        positions = await client.list_positions("222")
        assert positions[0].name == "Instrument 101"
        assert positions[0].ticker is None

    @pytest.mark.asyncio
    async def test_empty_portfolio(self, client, mock_request):
        route_mock(
            mock_request,
            {"/pnl": make_response({"clientPortfolio": {"credit": 0, "positions": []}})},
        )
        assert await client.list_positions("222") == []


class TestGetCash:
    @pytest.mark.asyncio
    async def test_cash_from_credit(self, client, mock_request):
        route_mock(mock_request, {"/pnl": make_response(PNL_RESPONSE)})
        cash = await client.get_cash("222")
        assert cash == [CashBalance(currency="USD", available=10000.5, total=10000.5)]


class TestListTransactions:
    @pytest.mark.asyncio
    async def test_trades_mapped_newest_first(self, client, mock_request):
        route_mock(
            mock_request,
            {
                "/trade/history": make_response(TRADE_HISTORY_RESPONSE),
                "/market-data/instruments": make_response(INSTRUMENTS_RESPONSE),
            },
        )
        transactions = await client.list_transactions("222")
        assert len(transactions) == 2
        assert all(isinstance(t, Transaction) for t in transactions)
        # Newest first: the Feb sell comes before the Jan buy.
        assert transactions[0].side is TradeSide.SELL
        assert transactions[0].date.startswith("2024-02-03")
        buy = transactions[1]
        assert buy.side is TradeSide.BUY
        assert buy.kind is TransactionKind.TRADE
        assert buy.gross_amount == 1000.0
        assert buy.fees == 2.5
        assert buy.net_amount == pytest.approx(-1000.0 + 100.0)
        assert buy.name == "Apple Inc."

    @pytest.mark.asyncio
    async def test_sell_net_amount_positive(self, client, mock_request):
        route_mock(
            mock_request,
            {
                "/trade/history": make_response(TRADE_HISTORY_RESPONSE),
                "/market-data/instruments": make_response(INSTRUMENTS_RESPONSE),
            },
        )
        transactions = await client.list_transactions("222")
        sell = next(t for t in transactions if t.side is TradeSide.SELL)
        # Sell: proceeds 200 + profit 10.
        assert sell.net_amount == pytest.approx(210.0)

    @pytest.mark.asyncio
    async def test_non_trade_kinds_return_empty(self, client, mock_request):
        result = await client.list_transactions(
            "222", kinds=[TransactionKind.DIVIDEND]
        )
        assert result == []
        mock_request.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_long_range_split_into_windows(self, client, mock_request):
        seen_min_dates = []

        async def handler(method, url, **kwargs):
            if "/trade/history" in url:
                seen_min_dates.append(kwargs["params"]["minDate"])
                return make_response({"items": []})
            return make_response({"instrumentDisplayDatas": []})

        mock_request.side_effect = handler
        await client.list_transactions(
            "222", from_date=date(2022, 1, 1), to_date=date(2024, 1, 1)
        )
        # ~2 years => at least 2 windows.
        assert len(seen_min_dates) >= 2

    @pytest.mark.asyncio
    async def test_invalid_range_raises(self, client):
        from etoro_api.exceptions import EtoroStateError

        with pytest.raises(EtoroStateError):
            await client.list_transactions(
                "222", from_date=date(2024, 2, 1), to_date=date(2024, 1, 1)
            )


class TestGetPortfolioValue:
    @pytest.mark.asyncio
    async def test_history_sorted_ascending(self, client, mock_request):
        route_mock(
            mock_request,
            {"/history": make_response(BALANCE_HISTORY_RESPONSE)},
        )
        points = await client.get_portfolio_value("222")
        assert points == [
            PortfolioValuePoint(date="2024-01-01", value=10000.0),
            PortfolioValuePoint(date="2024-01-02", value=10100.0),
        ]

    @pytest.mark.asyncio
    async def test_history_params_use_account_type(self, client, mock_request):
        route_mock(mock_request, {"/history": make_response(BALANCE_HISTORY_RESPONSE)})
        await client.get_portfolio_value("222")
        url = mock_request.call_args.args[1]
        assert "/balances/Real/222/history" in url
        params = mock_request.call_args.kwargs["params"]
        assert "fromDate" in params and "toDate" in params


class TestLoginOutcomeShape:
    def test_login_status_enum_available(self):
        assert LoginStatus.SUCCESS is not None


class TestGetInstrumentInfo:
    @pytest.mark.asyncio
    async def test_instrument_info_mapped(self, client, mock_request):
        mock_request.return_value = make_response(INSTRUMENTS_RESPONSE)
        info = await client.get_instrument_info(["101", "202"])
        assert info == {
            "101": {"name": "Apple Inc.", "ticker": "AAPL"},
            "202": {"name": "Gold", "ticker": "XAUUSD"},
        }

    @pytest.mark.asyncio
    async def test_instrument_info_bad_shape_raises(self, client, mock_request):
        from etoro_api import EtoroDataError

        mock_request.return_value = make_response({"unexpected": True})
        with pytest.raises(EtoroDataError):
            await client.get_instrument_info(["101"])