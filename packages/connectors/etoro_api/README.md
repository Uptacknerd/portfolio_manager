# etoro_api

Async Python client for the **eToro Public API**
(`https://public-api.etoro.com`), conforming to the
[`connectors-contract`](../connectors-contract) `BrokerConnector`
interface.

## Authentication

The eToro Public API uses two **static API keys** generated in the web
UI (Settings → Trading → API Key Management):

- `x-api-key` — application key
- `x-user-key` — user key (bound to one environment and permissions)

There is no password login, no 2FA, and no session to persist, so:

- `login()` / `login_with_2fa()` raise `ConnectorNotSupportedError`
- `capabilities.two_factor = False`, `capabilities.session_persistence = False`
- `verify_session()` validates the keys by calling `GET /api/v1/me`

Keys must be provided via the constructor (or environment variables in
the consuming application) — never hardcoded.

## Install

```bash
pip install -e .
# or with dev extras
pip install -e ".[dev]"
```

## Usage

```python
import asyncio

from connectors_contract import BrokerConnector
from etoro_api import EtoroClient


async def main() -> None:
    async with EtoroClient(api_key="...", user_key="...") as etoro:
        connector: BrokerConnector = etoro  # structural conformance
        accounts = await connector.list_accounts()
        for account in accounts:
            positions = await connector.list_positions(account.id)
            for position in positions:
                print(position.name, position.quantity, position.unrealized_pl)
            cash = await connector.get_cash(account.id)
            print(cash)


asyncio.run(main())
```

## Contract mapping

| Contract method | eToro endpoint | Notes |
| --- | --- | --- |
| `list_accounts()` | `GET /api/v1/me` | One account per environment (`realCid`/`demoCid`), USD base currency |
| `list_positions(account_id)` | `GET /api/v1/trading/info/{env}/pnl` + `GET /api/v1/market-data/instruments` | Names/tickers resolved from market data; `market_value = amount + pnL` |
| `get_cash(account_id)` | `GET /api/v1/trading/info/{env}/pnl` | Single `credit` figure (USD); no per-currency breakdown |
| `list_transactions(...)` | `GET /api/v1/trading/info/{env}/trade/history` | Closed trades only; windows < 1 year split automatically; `minDate` required |
| `get_portfolio_value(...)` | `GET /api/v1/balances/{type}/{id}/history` | End-of-day snapshots, last 12 months only |
| `verify_session()` | `GET /api/v1/me` | Key validation |
| `login()` / `login_with_2fa()` | — | `ConnectorNotSupportedError` (API-key auth) |
| `restore_session()` | — | `ConnectorNotSupportedError` (no session persistence) |

### Capabilities

```python
Capabilities(
    two_factor=False,
    session_persistence=False,
    multiple_accounts=False,
    positions=True,
    transactions=True,
    cash=True,
    portfolio_value_history=True,
    fractional_positions=True,
)
```

## Behavior

- **Rate limits**: the API allows 60 req/min per user key; HTTP 429 is
  retried up to 3 times honoring `Retry-After` (clamped to 60 s), then
  raises `EtoroRateLimitError`.
- **Errors** all root on the `connectors_contract` hierarchy:
  `EtoroError(ConnectorError)`, `EtoroAuthError(AuthenticationError)`,
  `EtoroDataError(ConnectorDataError)`, `EtoroHTTPError(ConnectorHTTPError)`.
- **Politeness**: optional `delay` between requests (default 0; the
  official API is designed for programmatic access).
- **Environments**: `environment="real"` (default) or `"demo"` routes
  the trading endpoints accordingly.

## Limitations

- Trade history only covers **closed** positions; open-position changes
  are not exposed as transactions.
- Portfolio value history is **end-of-day, 12 months max**.
- Cash is a single USD figure for the trading account (multi-currency
  cash *accounts* have separate endpoints not yet mapped).
- Order execution is out of scope (read-only connector).

## Tests

```bash
pytest
```

All HTTP is mocked; no live API calls are made.

## Research

See [RESEARCH.md](RESEARCH.md) for the endpoint contracts, sources,
and the analysis of the private web API (not used).