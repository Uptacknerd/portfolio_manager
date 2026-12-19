"""Async client for the eToro Public API.

Conforms to the ``connectors_contract.BrokerConnector`` protocol. The
eToro Public API authenticates with two static API keys (no password
login, no 2FA), so :meth:`EtoroClient.login` raises
``ConnectorNotSupportedError`` and session persistence is disabled.

Endpoints used (official eToro Public API, ``https://public-api.etoro.com``):

- ``GET /api/v1/me`` — identity (gcid, realCid, demoCid, username)
- ``GET /api/v1/trading/info/{real|demo}/pnl`` — positions and credit
- ``GET /api/v1/trading/info/{real|demo}/trade/history`` — closed trades
- ``GET /api/v1/balances`` — account balances
- ``GET /api/v1/balances/{accountType}/{accountId}/history`` — daily value
- ``GET /api/v1/market-data/instruments`` — instrument names/symbols
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from connectors_contract import (
    Account,
    CashBalance,
    Capabilities,
    LoginOutcome,
    LoginStatus,
    PortfolioValuePoint,
    Position,
    TradeSide,
    Transaction,
    TransactionKind,
    TwoFactorMethod,
    require_capability,
)

from .core import EtoroClientCore
from .exceptions import EtoroDataError, EtoroStateError

# eToro trade-history windows must be shorter than one year per request.
_HISTORY_WINDOW = timedelta(days=364)

_ACCOUNT_TYPES = ("Trading", "Cash", "Crypto", "Options", "MoneyFarm", "Spaceship")


class EtoroClient(EtoroClientCore):
    """Async client for the eToro Public API (read-only portfolio data)."""

    broker = "etoro"
    """Broker identifier (``connectors_contract`` convention)."""

    def __init__(
        self,
        api_key: str,
        user_key: str,
        *,
        environment: str = "real",
        **kwargs: Any,
    ) -> None:
        """Create the client.

        Args:
            api_key: ``x-api-key`` generated in eToro Settings -> Trading.
            user_key: ``x-user-key`` generated in eToro Settings -> Trading.
            environment: ``"real"`` or ``"demo"`` trading environment.
            **kwargs: Forwarded to :class:`EtoroClientCore` (``base_url``,
                ``user_agent``, ``delay``, ``max_retries``, ``client``).

        Raises:
            EtoroStateError: When *environment* is not ``real`` or ``demo``.
            EtoroAuthError: When either API key is missing.
        """
        if environment not in ("real", "demo"):
            raise EtoroStateError(
                f"environment must be 'real' or 'demo', got {environment!r}"
            )
        super().__init__(api_key, user_key, **kwargs)
        self.environment = environment

    @property
    def capabilities(self) -> Capabilities:
        """What this connector supports (``connectors_contract``).

        The Public API authenticates with static API keys, so there is no
        password login, no 2FA, and no session to persist. Cash is a
        single account-currency figure (no per-currency breakdown for the
        trading account).
        """
        return Capabilities(
            two_factor=False,
            two_factor_methods=(),
            session_persistence=False,
            multiple_accounts=False,
            positions=True,
            transactions=True,
            cash=True,
            portfolio_value_history=True,
            fractional_positions=True,
            currency_decimal_places=2,
        )

    # --- authentication (not applicable to API-key auth) ----------------

    async def login(self, username: str, password: str) -> LoginOutcome:
        """Not applicable: the eToro Public API uses static API keys.

        Raises:
            ConnectorNotSupportedError: Always — pass keys to the
                constructor instead.
        """
        raise_not_supported("login (use API keys in the constructor)")

    async def login_with_2fa(
        self,
        username: str,
        password: str,
        code: str,
        method: TwoFactorMethod,
        *,
        trusted_device: bool = False,
    ) -> LoginOutcome:
        """Not applicable: the eToro Public API has no 2FA flow."""
        raise_not_supported("login_with_2fa (API-key auth has no 2FA)")

    async def logout(self) -> None:
        """No-op: API-key auth has no server-side session to end."""

    async def restore_session(self, username: str) -> bool:
        """Not supported: sessions are not persisted (see capabilities)."""
        raise_not_supported("restore_session")

    async def verify_session(self) -> bool:
        """Check the API keys by calling ``GET /api/v1/me``.

        Returns:
            ``True`` when the keys are accepted.

        Raises:
            EtoroAuthError: When the keys are rejected.
        """
        await self.get_me()
        return True

    # --- identity --------------------------------------------------------

    async def get_me(self) -> dict[str, Any]:
        """Fetch the authenticated user profile (``GET /api/v1/me``)."""
        data = await self._get("/me")
        if not isinstance(data, dict):
            raise EtoroDataError("Unexpected /me response shape")
        return data

    # --- portfolio -------------------------------------------------------

    async def list_accounts(self) -> list[Account]:
        """List the trading account(s) of the authenticated user.

        The Public API exposes one trading account per environment
        (real/demo), identified by its customer id (``realCid``/``demoCid``).
        """
        me = await self.get_me()
        cid = me.get(f"{self.environment}Cid")
        if cid is None:
            raise EtoroDataError(
                f"/me response has no {self.environment}Cid field"
            )
        username = me.get("username") or str(cid)
        return [
            Account(
                id=str(cid),
                name=f"eToro {self.environment} account ({username})",
                account_type=self.environment,
                base_currency="USD",
            )
        ]

    async def list_positions(self, account_id: str) -> list[Position]:
        """List current open positions of the trading account.

        Args:
            account_id: Account id from :meth:`list_accounts` (the
                ``realCid``/``demoCid``); any value is accepted since the
                API keys already scope the account.

        Returns:
            One :class:`Position` per open position, in USD.
        """
        data = await self._get(f"/trading/info/{self.environment}/pnl")
        portfolio = _require_key(data, "clientPortfolio")
        raw_positions = portfolio.get("positions") or []
        names = await self._instrument_names(
            [p.get("instrumentId") for p in raw_positions if p.get("instrumentId") is not None]
        )
        positions: list[Position] = []
        for raw in raw_positions:
            instrument_id = raw.get("instrumentId")
            meta = names.get(instrument_id, {})
            amount = _as_float(raw.get("amount"))
            units = _as_float(raw.get("units"))
            open_rate = _as_float(raw.get("openRate"))
            pnl = _as_float(raw.get("pnL"))
            market_value = None
            if amount is not None and pnl is not None:
                market_value = amount + pnl
            positions.append(
                Position(
                    account_id=str(account_id),
                    name=meta.get("name") or f"Instrument {instrument_id}",
                    currency="USD",
                    quantity=units if units is not None else 0.0,
                    instrument_id=(
                        str(instrument_id) if instrument_id is not None else None
                    ),
                    ticker=meta.get("ticker"),
                    current_price=open_rate,
                    market_value=market_value,
                    unrealized_pl=pnl,
                )
            )
        return positions

    async def get_portfolio_value(
        self, account_id: str, period: str = "ONE_YEAR"
    ) -> list[PortfolioValuePoint]:
        """Fetch the daily account-value time series.

        The Public API only provides end-of-day balance history for the
        last 12 months; *period* is accepted for contract compatibility
        but longer ranges are clamped to 12 months.

        Args:
            account_id: Account id from :meth:`list_accounts`.
            period: Ignored beyond clamping to the available window.

        Returns:
            Points sorted by date ascending.
        """
        to_date = date.today()
        from_date = to_date - timedelta(days=364)
        account_type = self.environment.capitalize()  # "Real" / "Demo"
        data = await self._get(
            f"/balances/{account_type}/{account_id}/history",
            params={
                "fromDate": from_date.isoformat(),
                "toDate": to_date.isoformat(),
            },
        )
        points: list[PortfolioValuePoint] = []
        for entry in _iter_history_entries(data):
            day = entry.get("date") or entry.get("timestamp")
            value = _as_float(entry.get("balance") or entry.get("value"))
            if day is None or value is None:
                continue
            points.append(PortfolioValuePoint(date=str(day)[:10], value=value))
        points.sort(key=lambda p: p.date)
        return points

    # --- transactions & cash ---------------------------------------------

    async def list_transactions(
        self,
        account_id: str,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
        kinds: list[TransactionKind] | None = None,
    ) -> list[Transaction]:
        """List closed trades for the trading account.

        The Public API trade-history endpoint requires a ``minDate`` and
        limits each request window to less than one year; longer ranges
        are split into successive windows automatically.

        Args:
            account_id: Account id from :meth:`list_accounts`.
            from_date: Window start; defaults to 12 months ago.
            to_date: Window end; defaults to today.
            kinds: Only ``TransactionKind.TRADE`` exists in the source
                data; other kinds yield no results.

        Returns:
            Transactions sorted by close date, newest first.
        """
        if kinds is not None and TransactionKind.TRADE not in kinds:
            return []
        end = to_date or date.today()
        start = from_date or (end - timedelta(days=364))
        if start > end:
            raise EtoroStateError("from_date must be before to_date")

        transactions: list[Transaction] = []
        window_start = start
        while window_start < end:
            window_end = min(window_start + _HISTORY_WINDOW, end)
            transactions.extend(
                await self._fetch_trade_window(account_id, window_start, window_end)
            )
            window_start = window_end
        transactions.sort(key=lambda t: t.date, reverse=True)
        return transactions

    async def _fetch_trade_window(
        self, account_id: str, start: date, end: date
    ) -> list[Transaction]:
        data = await self._get(
            f"/trading/info/{self.environment}/trade/history",
            params={"minDate": start.isoformat()},
        )
        items = data.get("items") if isinstance(data, dict) else None
        if items is None:
            raise EtoroDataError("Unexpected trade-history response shape")
        names = await self._instrument_names(
            [i.get("instrumentId") for i in items if i.get("instrumentId") is not None]
        )
        end_iso = end.isoformat()
        result: list[Transaction] = []
        for item in items:
            close_ts = str(item.get("closeTimestamp") or "")
            if close_ts and close_ts[:10] > end_iso:
                continue
            instrument_id = item.get("instrumentId")
            meta = names.get(instrument_id, {})
            is_buy = bool(item.get("isBuy"))
            investment = _as_float(item.get("investment"))
            fees = _as_float(item.get("fees"))
            net_profit = _as_float(item.get("netProfit"))
            units = _as_float(item.get("units"))
            open_rate = _as_float(item.get("openRate"))
            net_amount = None
            if investment is not None:
                net_amount = -investment if is_buy else investment
                if net_profit is not None:
                    net_amount += net_profit
            result.append(
                Transaction(
                    id=str(item.get("positionId") or item.get("orderId")),
                    account_id=str(account_id),
                    date=close_ts or str(item.get("openTimestamp") or ""),
                    side=TradeSide.BUY if is_buy else TradeSide.SELL,
                    kind=TransactionKind.TRADE,
                    currency="USD",
                    instrument_id=(
                        str(instrument_id) if instrument_id is not None else None
                    ),
                    name=meta.get("name"),
                    ticker=meta.get("ticker"),
                    quantity=units,
                    price=open_rate,
                    gross_amount=investment,
                    fees=fees,
                    net_amount=net_amount,
                )
            )
        return result

    async def get_cash(self, account_id: str) -> list[CashBalance]:
        """List the trading-account cash balance.

        The Public API exposes a single ``credit`` figure (USD) for the
        trading account; no per-currency breakdown is available.
        """
        data = await self._get(f"/trading/info/{self.environment}/pnl")
        portfolio = _require_key(data, "clientPortfolio")
        credit = _as_float(portfolio.get("credit"))
        if credit is None:
            raise EtoroDataError("PnL response has no clientPortfolio.credit")
        return [CashBalance(currency="USD", available=credit, total=credit)]

    # --- instrument metadata ---------------------------------------------

    async def get_instrument_info(
        self, instrument_ids: list[str]
    ) -> dict[str, dict[str, str | None]]:
        """Look up instrument metadata by numeric eToro instrument id.

        Args:
            instrument_ids: Instrument ids as strings (e.g. ``["101"]``).

        Returns:
            Mapping of instrument id to ``{"name", "ticker"}``; ids the
            API does not know are absent from the result.

        Raises:
            EtoroDataError: When the response cannot be parsed.
        """
        data = await self._get(
            "/market-data/instruments",
            params={"instrumentIds": ",".join(str(i) for i in instrument_ids)},
        )
        entries = (
            data.get("instrumentDisplayDatas") if isinstance(data, dict) else None
        )
        if entries is None:
            raise EtoroDataError(
                "Unexpected market-data instruments response shape"
            )
        result: dict[str, dict[str, str | None]] = {}
        for entry in entries:
            iid = entry.get("instrumentID", entry.get("instrumentId"))
            if iid is None:
                continue
            result[str(iid)] = {
                "name": entry.get("instrumentDisplayName") or entry.get("name"),
                "ticker": entry.get("symbolFull") or entry.get("symbol"),
            }
        return result

    async def _instrument_names(
        self, instrument_ids: list[Any]
    ) -> dict[Any, dict[str, str | None]]:
        """Resolve instrument ids to display names and tickers.

        Uses ``GET /api/v1/market-data/instruments``; failures are
        non-fatal (positions still map with id-based names).
        """
        unique = sorted({i for i in instrument_ids if i is not None})
        if not unique:
            return {}
        try:
            data = await self._get(
                "/market-data/instruments",
                params={"instrumentIds": ",".join(str(i) for i in unique)},
            )
        except Exception:
            return {}
        result: dict[Any, dict[str, str | None]] = {}
        entries = data.get("instrumentDisplayDatas") if isinstance(data, dict) else None
        for entry in entries or []:
            iid = entry.get("instrumentID", entry.get("instrumentId"))
            if iid is None:
                continue
            result[iid] = {
                "name": entry.get("instrumentDisplayName") or entry.get("name"),
                "ticker": entry.get("symbolFull") or entry.get("symbol"),
            }
        return result


def raise_not_supported(operation: str) -> None:
    """Raise ``ConnectorNotSupportedError`` for *operation*."""
    require_capability(False, f"eToro {operation}")


def _require_key(data: Any, key: str) -> dict[str, Any]:
    if not isinstance(data, dict) or key not in data:
        raise EtoroDataError(f"Response is missing the {key!r} field")
    value = data[key]
    if not isinstance(value, dict):
        raise EtoroDataError(f"Response field {key!r} is not an object")
    return value


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _iter_history_entries(data: Any) -> list[dict[str, Any]]:
    """Extract history entries from the balances-history response.

    The response shape varies (``balances[]``, ``history[]``, or a bare
    list); all known variants are handled defensively.
    """
    if isinstance(data, list):
        return [e for e in data if isinstance(e, dict)]
    if isinstance(data, dict):
        for key in ("balances", "history", "items", "data"):
            value = data.get(key)
            if isinstance(value, list):
                return [e for e in value if isinstance(e, dict)]
    return []