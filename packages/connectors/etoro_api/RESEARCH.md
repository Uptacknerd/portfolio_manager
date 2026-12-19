# eToro API Research — Request/Response Contracts

> Research date: 2026-12-14. Sources: official eToro developer portal (api-portal.etoro.com, fetched live) and community reverse-engineering projects on GitHub (source code read directly).
>
> **Confidence legend**
> - ✅ **Verified (official)** — documented in the official eToro Public API portal (OpenAPI spec embedded in docs).
> - 🟡 **Community-verified** — read directly from working client source code (not just blog claims), but against the *private* web API which may have changed.
> - ❓ **Community-reported / unverified** — single source, plausible but not cross-checked.

---

## Executive summary / recommendation

There are **two distinct APIs**:

1. **Official eToro Public API** — `https://public-api.etoro.com/api/v1` (and `/api/v2`).
   Authenticated with two static keys generated in the web UI (Settings → Trading → API Key Management):
   `x-api-key` (public app key) + `x-user-key` (user key), plus a per-request `x-request-id` UUID.
   It covers **everything needed for a portfolio tracker**: open positions + P&L, cash/credit,
   trade history, account balances, balance history (12 months of daily snapshots), identity,
   market data, watchlists, and order execution. Rate limits are documented (60 req/min default).
   **This is the recommended base for the httpx client** — no password login, no 2FA scraping, no CSRF tokens.

2. **Private web API** — `https://www.etoro.com/api/...` and `https://www.etoro.com/sapi/...`.
   Used by the etoro.com web app. Session-based (cookies + STS bearer token + `x-csrf-token`).
   No official documentation; no public repo documents a pure-HTTP password login (all community
   projects use Selenium/browser automation to obtain the token). Fragile, ToS-risky, and
   unnecessary given (1). Documented below for completeness.

---

## Part A — Official eToro Public API (recommended)

### A.0 Authentication & headers

- **Base URL:** `https://public-api.etoro.com` (paths under `/api/v1` or `/api/v2`).
- **Auth:** exactly one of:
  - `x-api-key: <PUBLIC_API_KEY>` + `x-user-key: <USER_KEY>` (mutually exclusive with OAuth — sending both is rejected), or
  - `Authorization: Bearer <OAuth2 access token>` (OAuth 2.0 / OIDC SSO available).
- **Required header on every request:** `x-request-id: <UUIDv4>`.
- Keys are generated in the web UI: Settings → Trading → API Key Management → Create New Key.
  Each key is bound to one environment (Demo or Real) and to Read and/or Write permissions;
  optional IP whitelist and expiration. Account must be verified for the API-key section to appear.
- Source: https://api-portal.etoro.com/core/getting-started/authentication.md ✅

Example:

```bash
curl -X GET "https://public-api.etoro.com/api/v1/trading/info/real/pnl" \
  -H "x-api-key: <PUBLIC_KEY>" \
  -H "x-user-key: <USER_KEY>" \
  -H "x-request-id: $(uuidgen)"
```

### A.1 Rate limits ✅

Source: https://api-portal.etoro.com/core/getting-started/rate-limits.md

- Tracked **per user key**, 1-minute rolling window; `429 Too Many Requests` on exceed.
- **60 req/min** (shared quota): most GETs — market data, portfolio/P&L, user info, watchlist reads.
- **20 req/min**: state-changing / heavier queries (watchlist writes, feed posts, detailed user trade info).
- **Club-tier-scaled** for order execution & eligibility checks: Bronze 20, Silver/Gold 50, Platinum/PlatinumPlus 100, Diamond 200 req/min.
- Response headers: `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset`, `RateLimit-Policy` (`60;w=60`), and `Retry-After` on 429.
- Community client `danfulton72/ha-etoro` implements retry-on-429 honoring `Retry-After` (clamped 1–60 s, max 3 retries) — good pattern to copy.

### A.2 Identity — `GET /api/v1/me` ✅

Returns the authenticated user's identifiers and profile.

Response fields (OpenAPI `meResponse`):

```json
{
  "gcid": 123456,
  "realCid": 789012,
  "demoCid": 345678,
  "username": "johndoe",
  "firstName": "John",
  "middleName": "Q",
  "lastName": "Doe",
  "playerLevel": 3,
  "gender": 1,
  "language": 1,
  "dateOfBirth": "1990-01-01",
  "avatarUrl": "https://etoro-cdn.etorostatic.com/avatars/150X150/johndoe.jpg",
  "scopes": ["etoro-public:real:read", "etoro-public:user-info:read"]
}
```

- `gcid` = global customer ID; `realCid`/`demoCid` = per-account customer IDs.
- `playerLevel`: 1 Bronze, 2 Platinum, 3 Gold, 4 Internal, 5 Silver, 6 PlatinumPlus, 7 Diamond.
- Source: https://api-portal.etoro.com/api-reference/identity/get-authenticated-user-profile.md

### A.3 Portfolio / positions — `GET /api/v1/trading/info/{real|demo}/pnl` ✅

Aliases (same operation): `GET /api/v1/trading/info/portfolio` (real), `GET /api/v1/trading/info/real/portfolio`.
Rate limit: 60/min shared with `/api/v1/trading/info/portfolio` and `GET /api/v2/trading/info/instrument-breakdown`.

Response (schema `PortfolioResponseWithPnl`; official example, trimmed):

```json
{
  "clientPortfolio": {
    "credit": 10000.5,
    "unrealizedPnL": 251,
    "bonusCredit": 500,
    "positions": [
      {
        "positionId": 9001,
        "cid": 123,
        "openDateTime": "2024-01-01T09:00:00Z",
        "openRate": 1.2345,
        "instrumentId": 101,
        "isBuy": true,
        "takeProfitRate": 1.5,
        "stopLossRate": 1.2,
        "mirrorId": 1,
        "parentPositionId": 8001,
        "amount": 1000,
        "leverage": 2,
        "orderId": 5001,
        "orderType": 1,
        "units": 10.5,
        "totalFees": 2.5,
        "initialAmountInDollars": 1000,
        "isTslEnabled": false,
        "isSettled": true,
        "initialUnits": 10.5,
        "unitsBaseValueDollars": 1000,
        "isDiscounted": false,
        "openConversionRate": 1,
        "pnlVersion": 1,
        "totalExternalFees": 0,
        "totalExternalTaxes": 0,
        "lotCount": 1,
        "pnL": 100.25,
        "closeRate": 1.25,
        "timestamp": "2024-01-01T12:00:00Z"
      }
    ],
    "orders": [ { "orderId": 5001, "instrumentId": 101, "isBuy": true, "amount": 1000, "leverage": 2, "units": 10.5, "...": "..." } ],
    "ordersForOpen": [ { "orderId": 1001, "orderType": 1, "statusId": 1, "instrumentId": 101, "amount": 1000, "amountInUnits": 10.5, "mirrorId": 1, "frozenAmount": 0, "totalExternalCosts": 5 } ],
    "ordersForClose": [ { "orderId": 2001, "orderType": 2, "positionId": 3001, "unitsToDeduct": 5 } ],
    "ordersForCloseMultiple": [ { "orderId": 3001, "orderType": 3, "pendingClosePositionIds": [3001, 3002] } ],
    "mirrors": [
      {
        "mirrorId": 1, "cid": 123, "parentCid": 456,
        "stopLossPercentage": 15.5, "isPaused": false, "copyExistingPositions": true,
        "availableAmount": 5000, "stopLossAmount": 750,
        "initialInvestment": 10000, "depositSummary": 12000, "withdrawalSummary": 2000,
        "closedPositionsNetProfit": 350.75,
        "parentUsername": "parent_user",
        "startedCopyDate": "2024-01-01T09:00:00Z",
        "positions": [ { "...same shape as positions[]..." : true } ],
        "ordersForOpen": [], "ordersForClose": [], "ordersForCloseMultiple": []
      }
    ]
  }
}
```

Key fields for a portfolio tracker:
- `credit` — account cash balance (USD-equivalent; see A.4 for the official cash formula).
- `positions[].instrumentId`, `amount` (USD invested), `units`, `openRate`, `isBuy`, `leverage`, `pnL` (unrealized), `openDateTime`, `totalFees`.
- `mirrors[]` — copy-trading relationships with their own `positions[]` and `closedPositionsNetProfit`.
- Note: instrument *name/ticker* is NOT in this response — resolve via market-data endpoints (A.8).

Official formulas (from guides, ✅):
- **Available cash** = `credit − (Σ ordersForOpen[i].amount where mirrorID=0 + Σ orders[i].amount)`
- **Total invested** = `Σ positions[i].amount + Σ mirrors[i].positions[j].amount + Σ (mirrors[i].availableAmount − mirrors[i].closedPositionsNetProfit) + Σ ordersForOpen(mirrorID=0).amount + Σ orders.amount + Σ ordersForOpen(mirrorID=0).totalExternalCosts`
- **Unrealized P&L** = `Σ positions[i].unrealizedPnL.pnL + Σ mirrors[i].positions[j].unrealizedPnL.pnL + Σ mirrors[i].closedPositionsNetProfit`
- **Equity** = available cash + total invested + unrealized P&L (USD only).

Sources:
- https://api-portal.etoro.com/api-reference/trading--real/get-account-pnl-and-portfolio-details.md
- https://api-portal.etoro.com/core/guides/calculate-equity.md
- https://api-portal.etoro.com/core/guides/calculate-profit-loss.md
- Community confirmation of the same endpoint/shape: `owensy/MMM-eToro:node_helper.js` (uses `clientPortfolio.positions[]`, `amount`, `unrealizedPnL.pnL`, `instrumentID`) and `danfulton72/ha-etoro:custom_components/etoro/const.py` (`ENDPOINT_PNL_TEMPLATE = "/trading/info/{env}/pnl"`).

### A.3b Aggregated portfolio snapshot — `GET|POST /api/v1/trading/info/{demo/}aggregate-portfolio` ✅

Returns portfolio grouped by instrument with account totals — arguably the best single call for a tracker.

Query params: `conversionMode` (`eToroApp`|`Realtime`, default `eToroApp`), `instrumentIds[]`, `mirrorIds[]` (0 = direct holdings), `pnlLevel` (`None`|`Pnl`|`DailyPnl`, default `Pnl`), `dailyCutoffUtc` (required when `pnlLevel=DailyPnl`).

Response (official schema summary):

```json
{
  "cid": 123,
  "timestamp": "2026-12-14T10:00:00Z",
  "accountCurrency": "USD",
  "accountTotals": {
    "accountBalance": 12000.0,
    "accountAvailableCash": 11500.0,
    "accountFrozenCash": 500.0,
    "accountTotalUsedMargin": 8000.0,
    "accountCurrentPnl": 250.0,
    "accountTotalValue": 20250.0,
    "dailyGainAccountCurrency": 40.0,
    "yesterdayTotalValue": 20210.0,
    "dailyGainAccountCurrencyPercent": 0.2
  },
  "instrumentAggregates": [
    {
      "instrumentId": 101,
      "assetCurrency": "USD",
      "netContracts": 2, "netUnits": 10.5,
      "totalMarginAccountCurrency": 2000.0,
      "totalMarginAssetCurrency": 2000.0,
      "netCurrentExposureAccountCurrency": 2250.0,
      "netInitialExposureAccountCurrency": 2000.0,
      "accountCurrencyReturn": 250.0,
      "pnlAssetCurrency": 250.0,
      "accountCurrencyRoePercent": 12.5,
      "totalFees": 3.5, "totalFeesAcctCcy": 3.5,
      "totalTaxes": 0.0, "totalTaxesAcctCcy": 0.0,
      "liquidationValueAccountCurrency": 2250.0
    }
  ]
}
```

Source: https://api-portal.etoro.com/api-reference/trading--real/get-aggregated-portfolio-snapshot.md (search result excerpt) ✅

### A.4 Accounts & balances — `GET /api/v1/balances` ✅

Query params: `accountTypes` (comma list: `Trading,Cash,Options,Crypto,MoneyFarm,Spaceship,Plaee`; unrecognised values silently ignored), `displayCurrency` (ISO 4217, default USD), `includeZeroBalances` (bool, default false), `includeSubAccounts` (bool, default false), `expand=equityDetails`.

Response (`GetBalancesResponse`, partial): `gcid`, `totalBalance`, `displayBalance`, per-account entries with `accountType`, account id, balances, and (with `expand=equityDetails`) `equityDetails.available` / `equityDetails.spendableBalanceInFiat`.

**Important caveat (official):** `totalBalance`/`displayBalance` are *portfolio value*, not spendable cash, for Trading/Options/MoneyFarm/Spaceship/Plaee/Crypto. Only Cash accounts equal available cash. `equityDetails` amounts are in each account's native currency.

Related endpoints (all ✅, 60/min):
- `GET /api/v1/balances/{accountType}/{accountId}` — single account balance (accountType path segment must be **lowercase**; 404 = account doesn't exist).
- `GET /api/v1/balances/by-account-type` — balances grouped by account type.
- `GET /api/v1/balances/history` — historical balance snapshots (aggregated).
- `GET /api/v1/balances/{accountType}/{accountId}/history` — end-of-day snapshots for one account; last 12 months, max 365-day range; params `fromDate`/`toDate` (`YYYY-MM-DD`), `displayCurrency`, `includeSubAccounts`.

Sources:
- https://api-portal.etoro.com/api-reference/balances/get-aggregated-balances.md
- https://api-portal.etoro.com/api-reference/balances/get-balance-for-a-specific-account.md
- https://api-portal.etoro.com/api-reference/balances/get-account-balance-history.md

### A.5 Cash per currency / cash accounts

- Trading-account cash: use `credit` from A.3 (single USD figure) or `accountTotals.accountBalance` from A.3b (account currency). The public API does **not** expose a per-currency cash breakdown for the trading account in the pages reviewed.
- Cash (multi-currency) accounts: `GET /api/v1/money/accounts/cash/{accountId}/transactions` — cursor-paginated (`pageSize` ≤ 500, `pageToken`/`nextPageToken`). Transaction fields: `id`, `accountId`, `transactionType` (`card|internalTransfer|bankTransfer|balanceAdjustment`), `transactionSubtype`, `direction` (`debit|credit`), `status` (`settled|authorized|...`), `amount` (decimal string), `currency`, `originalAmount`/`originalCurrency`/`conversionRate`, `postedAt`, `counterparty{name,type}`. ✅
  Source: https://api-portal.etoro.com/api-reference/cash-accounts/list-cash-account-transactions-paginated.md

### A.6 Trade history — `GET /api/v1/trading/info/{real|demo}/trade/history` ✅

Aliases: `GET /api/v1/trading/info/trade/history` (real), `GET /api/v1/trading/info/trade/demo/history` (demo).

Query params:
- `minDate` (required, `YYYY-MM-DD`) — start of window; **max lookback per request < 1 year** (1 year − 1 day); split longer ranges into successive windows.
- `page`, `pageSize` — pagination within each window.

Response `items[]` (closed trades):

```json
{
  "items": [{
    "positionId": 9001,
    "orderId": 5001,
    "socialTradeId": 0,
    "parentPositionId": 8001,
    "instrumentId": 101,
    "isBuy": true,
    "leverage": 2,
    "openRate": 1.2345,
    "openTimestamp": "2024-01-01T09:00:00Z",
    "closeRate": 1.25,
    "closeTimestamp": "2024-01-05T12:00:00Z",
    "stopLossRate": 1.2,
    "takeProfitRate": 1.5,
    "trailingStopLoss": false,
    "investment": 1000.0,
    "initialInvestment": 1000.0,
    "netProfit": 100.25,
    "fees": 2.5,
    "units": 10.5
  }]
}
```

Note: 404s on this route may indicate malformed requests (validation failures surface as 404, per docs).
Source: https://api-portal.etoro.com/api-reference/trading--real/list-trading-history.md

### A.7 Portfolio value history / performance

- **Daily account value:** `GET /api/v1/balances/{accountType}/{accountId}/history` (A.4) — end-of-day snapshots, 12 months. ✅ Best fit for an equity curve.
- **Monthly/yearly performance stats:** `GET` user performance history (Users Info tag) — "comprehensive historical monthly and yearly performance data including gain percentages, risk-adjusted returns, and detailed trading statistics… aggregated and time-series performance metrics." ✅ (page: https://api-portal.etoro.com/api-reference/users-info/get-user-performance-history)
- **Gain time-series:** User Stats tag "Get investor gain time-series" — gain values as decimal fractions (0.06 = 6%). ✅
- **Asset allocation / market exposure history:** User Stats tag, daily breakdowns, `period` OR `minDate`+`maxDate`; 403 if portfolio owner opted out. ✅

### A.8 Market data (for instrument names/tickers) ✅

- `GET /api/v1/market-data/instruments?instrumentIds=1,2,3` → `instrumentDisplayDatas[]` with `instrumentID`, `instrumentDisplayName`, `symbolFull`, `images[]` (community clients read `name`/`symbol` from here; note casing variants `instrumentId`/`instrumentID` — `ha-etoro` normalizes both).
- `GET /api/v1/market-data/instruments/rates?instrumentIds=...` → per-instrument `bid`, `ask`, `lastDailyClose`.
- Search endpoints: "Search for Instruments", "Search for securities (instruments) by ID or symbol", "Search instruments by free-text query".
- Guide: https://api-portal.etoro.com/core/guides/get-instrument-id.md
- Rate limit: 120 req/min shared for market-data group.
- Community confirmation: `owensy/MMM-eToro:node_helper.js` (metaUrl `/market-data/instruments`, reads `instrumentDisplayDatas`, `instrumentDisplayName`, `images[].uri`); `mvolli/etoro_v3:src/bot/api/client.py` (BASE_URL `https://public-api.etoro.com/api/v1`, headers `x-api-key`, `x-user-key`, `x-request-id`).

### A.9 Order execution (for completeness) ✅

- Open: `POST /api/v1/trading/execution/{demo/}market-open-orders/...` (e.g. `/by-amount`).
- Close: `DELETE /api/v1/trading/execution/{demo/}market-close-orders/...`; confirm outcome via `GET /api/v1/trading/info/{env}/orders/{orderId}`.
- Demo routing pattern confirmed in `orkblutt/etoro-mcp:src/client/etoro-client.ts` (`executionPath()`/`infoPath()` insert `/demo`).
- Rate limits scale with Club tier (A.1).

---

## Part B — Private web API (www.etoro.com) — community reverse-engineered

> ⚠️ Undocumented, subject to change and blocking, and likely against eToro ToS. Every community project that authenticates does so through a real browser (Selenium/Chrome) because the login flow involves STS tokens and anti-automation. **No public repo documents a pure-HTTP `POST /api/user/authentication` password login** — see gaps section.

### B.1 Authentication (community-verified mechanism: browser-based) 🟡

From `ok24601/etoro-api` (Kotlin, 107★, actively maintained — `src/main/kotlin/ok/work/etoroapi/client/browser/EtoroBrowserContext.kt`):

1. Open `https://www.etoro.com/login` in Chrome (Selenium), fill `#username` / `#password`, click `.blue-btn`.
2. After login, read from the browser:
   - **STS bearer token**: `JSON.parse(atob(localStorage.loginData)).stsData_app_1.accessToken`
   - **Token expiry**: `...stsData_app_1.expirationUnixTimeMs`
   - **CSRF token**: `localStorage.cToken`
   - **Customer IDs**: `JSON.parse(atob(localStorage.loginData)).authenticationData.realCid` / `.demoCid`
   - **Cookies**: all browser cookies serialized as `name=value; ...`
3. Re-login when `expirationUnixTimeMs` passes.

**2FA:** not handled by any project found — the Selenium flow would just wait for the human; no repo documents a 2FA API endpoint. ❓

**Session cookies:** projects pass through whatever cookies the browser session has (eToro sets `eToro-Session-Id` and friends); no repo enumerates the exact cookie names as a contract. ❓

**Logout:** no endpoint documented in any source found. ❓

### B.2 Required headers for private API calls 🟡

From `ok24601/etoro-api:src/main/kotlin/ok/work/etoroapi/client/RequestUtils.kt` (verbatim header set):

```
authority: www.etoro.com
accounttype: Demo | Real
x-sts-appdomain: https://www.etoro.com
content-type: application/json;charset=UTF-8
accept: application/json, text/plain, */*
x-sts-gatewayappid: 90631448-9A01-4860-9FA5-B4EBCDE5EA1D
applicationidentifier: ReToro
applicationversion: 326.0.3        (later code shows 332.0.5)
origin: https://www.etoro.com
sec-fetch-site: same-origin
sec-fetch-mode: cors
sec-fetch-dest: empty
user-agent: Mozilla/5.0 (Macintosh; ...) Chrome/90 Safari/537.36
authorization: <STS accessToken>
referer: https://www.etoro.com/login   (or /portfolio/history, /watchlists)
cookie: <browser cookies>
x-csrf-token: <localStorage cToken>
x-sts-clienttime: <ISO-8601 local datetime, no millis>
```

Also observed in the in-browser fetch variant: `x-sts-autologin: true`.
Every request URL carries `client_request_id=<uuid>` query param.

### B.3 Login data / user info — `GET /api/logindata/v1.1/logindata` 🟡

`https://www.etoro.com/api/logindata/v1.1/logindata?client_request_id=<uuid>&conditionIncludeDisplayableInstruments=false&conditionIncludeMarkets=false&conditionIncludeMetadata=false&conditionIncludeMirrorValidation=false`

Response envelope (BFF aggregation):

```json
{
  "AggregatedResult": {
    "ApiResponses": {
      "CurrentUserData": { "StatusCode": 200, "Content": { "users": [ { "realCID": 123, "demoCID": 456, "...": "..." } ] } },
      "PrivatePortfolio": { "StatusCode": 200, "Content": { "ClientPortfolio": { "...": "..." } } },
      "MirrorsUserData":  { "StatusCode": 200, "Content": { "users": [ { "realCID": 0, "...": "..." } ] } }
    }
  }
}
```

Source: `ok24601/etoro-api:.../UserContext.kt` and `.../browser/BrowserHttpClient.kt`.

### B.4 Positions (private) — via logindata aggregation 🟡

Positions are read from the same logindata response:
`AggregatedResult.ApiResponses.PrivatePortfolio.Content.ClientPortfolio.Positions[]`

Position object fields (Kotlin data class `EtoroPosition`, Jackson-mapped from the JSON — field names are PascalCase in the raw JSON):

```json
{
  "PositionID": "1621284697",
  "InstrumentID": "100000",
  "IsBuy": true,
  "Leverage": 2,
  "StopLossRate": 8000.0,
  "TakeProfitRate": 13000.0,
  "IsTslEnabled": false,
  "View_MaxPositionUnits": 0,
  "View_Units": 0.01,
  "View_openByUnits": false,
  "Amount": 100.0,
  "ViewRateContext": { "ClientViewRate": 10100.1 },
  "OpenDateTime": "2020-02-22T11:28:53.3993309",
  "IsDiscounted": false,
  "OpenRate": 10100.1,
  "CloseRate": null,
  "NetProfit": null,
  "CloseDateTime": null
}
```

Cash: `...ClientPortfolio.Credit` (double). Mirrors: `...ClientPortfolio.Mirrors[]` (each with `MirrorID`, `ParentCID`, `Positions[]`).
Source: `ok24601/etoro-api:.../EtoroHttpClient.kt` (`getPositions`, `getCash`, `getMirrors`).

### B.5 Trade history (private) — `GET /sapi/trade-data-{real|demo}/history/private/credit/flat` 🟡

`https://www.etoro.com/sapi/trade-data-real/history/private/credit/flat?ItemsPerPage=100&PageNumber=1&StartTime=<ISO>&client_request_id=<uuid>`

Response: `{ "HistoryPositions": [ { ...same PascalCase position shape... } ] }`.
Source: `ok24601/etoro-api:.../EtoroHttpClient.kt` (`getHistoryPositions`) and `BrowserHttpClient.kt` (`fetchHistory`).

### B.6 Public portfolio endpoints (no auth beyond cookies) 🟡

From `ChristianSenning/eToroSBot:eToroSBot.bash` (curl + cookie jar):

- `GET https://www.etoro.com/api/logininfo/v1.1/users/{username}` → resolves trader CID.
- `GET https://www.etoro.com/sapi/trade-data-real/live/public/portfolios?format=json&cid={cid}` → `{ "AggregatedPositions": [ { "InstrumentID": ..., "Direction": ... } ], "AggregatedMirrors": ..., "CreditByRealizedEquity": ... }`
- `GET https://www.etoro.com/sapi/trade-data-real/live/public/positions?format=json&InstrumentID={id}&cid={cid}` → `{ "PublicPositions": [ { "PositionID": ..., "OpenDateTime": ..., "OpenRate": ..., "InstrumentID": ..., "IsBuy": ..., "TakeProfitRate": ..., "StopLossRate": ..., "Amount": ..., "CurrentRate": ..., "NetProfit": ..., "Leverage": ... } ] }`
- `GET https://www.etoro.com/sapi/trade-data-real/history/public/credit/flat/aggregated?CID={cid}&StartTime={ISO}&format=json` → `{ "TotalClosedTrades": n, "TotalClosedManualPositions": ... }`
- `GET https://www.etoro.com/sapi/trade-data-real/history/public/credit/flat?CID={cid}&ItemsPerPage=30&PageNumber=n&StartTime={ISO}&format=json` → `{ "PublicHistoryPositions": [...] }`

Blocking behavior observed by the bot: responses containing `failureReason` mean "blocked / new cookie required"; it retries with backoff (20 s × attempt, up to 10 tries).

### B.7 Instrument metadata (static CDN, no auth) 🟡

- `GET https://api.etorostatic.com/sapi/instrumentsmetadata/V1.1/instruments/bulk?bulkNumber=1&totalBulks=1&cv=<hash>` → `{ "InstrumentDisplayDatas": [ { "InstrumentID", "SymbolFull", "InstrumentDisplayName", "Images": [ { "Width", "Height", "Uri" } ] } ] }`
- `GET https://api.etorostatic.com/sapi/instrumentsmetadata/V1.1/instruments?cv=<hash>` → same shape, full list.
- Candles (legacy, unauthenticated): `GET https://candle.etoro.com/candles/asc.json/OneHour/480/100000` (from `Menox10/Etoro-history-downloader:history_bitcoin.py`).
Source: `ok24601/etoro-api:.../EtoroHttpClient.kt` (`getInstruments`, `getInstrumentIDs`).

### B.8 Position open/close (private) 🟡

- Open: `POST https://www.etoro.com/sapi/trade-{real|demo}/positions?client_request_id=<uuid>` with PascalCase body (`InstrumentID`, `IsBuy`, `Leverage`, `StopLossRate`, `TakeProfitRate`, `IsTslEnabled`, `View_MaxPositionUnits`, `View_Units`, `Amount`, `ViewRateContext.ClientViewRate`, `IsDiscounted`) → response `{ "Token": "<transaction id>" }`.
- Update SL/TP: `PUT /sapi/trade-{env}/positions/{positionID}?client_request_id=<uuid>`.
- Close: `DELETE /sapi/trade-{env}/positions/{positionID}?PositionID={id}&client_request_id=<uuid>` (empty JSON body).
- Instrument eligibility: `POST /sapi/trade-real/instruments/private/index?client_request_id=<uuid>` body `{"InstrumentDataFilters":["PrivateTradingDataOnly"],"instrumentIds":[<id>],"DelayIntervalMS":888}` → `{ "PrivateInstruments": [ { "Leverages": [...], "MinPositionAmount": n, "MinPositionAmountAbsolute": n, "MaxStopLossPercentage": n, "Precision": n, "AllowDiscountedRates": bool, "MaxPositionUnits": n } ] }`.
Source: `ok24601/etoro-api:.../EtoroHttpClient.kt`, `BrowserHttpClient.kt`.

---

## Part C — Gaps & uncertainties

1. **No verified pure-HTTP password login for the private API.** The task asked about `POST /api/user/authentication`, 2FA submission endpoints, `eToro-Session-Id` cookie contracts, and a logout endpoint. **No public repository or doc found documents these.** Every working community client (ok24601/etoro-api, Gsak3l/EToro-Trading-Bot, etoro-selenium projects) authenticates via Selenium and harvests `localStorage.loginData` (STS token) + cookies + `cToken`. The `api/user/authentication` endpoint name could not be confirmed from any source — treat as unverified. If a pure-HTTP login is required, it would need live traffic capture (browser devtools) against a test account.
2. **Private API drift:** `ok24601/etoro-api` shows application versions 326.0.3 → 332.0.5 between files; header sets and the `x-sts-gatewayappid` may be stale. The private API is not versioned for third parties and can change/block without notice (the eToroSBot bot explicitly handles "blocked, new cookie required" states).
3. **Per-currency cash breakdown** for the trading account is not exposed by the public API pages reviewed; only aggregate `credit` (USD) and account-currency totals. Cash *accounts* (multi-currency) have their own endpoints.
4. **Portfolio value history** via the public API is end-of-day, 12-month-limited (`/balances/.../history`). Intraday equity curves would require polling `/trading/info/.../pnl` and storing snapshots.
5. `mkhaled87/etoro-api` (Python, 67★) is generated from the *old* OpenAPI spec of the public API — useful as a typed-model reference but predates the current portal (spec version seen: v1.461.0).
6. GitHub code-search was not available in this environment; discovery relied on repository search + direct file reads. A repo specifically named "etoro-api python" documenting the private login was not found (searches for `etoro private api`, `etorologin`, `etoro authentication token` returned 0 results).

## Source index

| Source | What it verifies |
|---|---|
| https://api-portal.etoro.com (llms.txt, authentication.md, rate-limits.md, guides, api-reference pages) | All of Part A — official, current (OpenAPI v1.461.0) |
| `ok24601/etoro-api` (Kotlin; `EtoroHttpClient.kt`, `RequestUtils.kt`, `UserContext.kt`, `browser/BrowserHttpClient.kt`, `browser/EtoroBrowserContext.kt`) | All of Part B — private API headers, logindata envelope, position/history shapes, Selenium token harvest |
| `ChristianSenning/eToroSBot:eToroSBot.bash` | Public sapi endpoints, cookie-based auth, blocking behavior |
| `danfulton72/ha-etoro` (`custom_components/etoro/api.py`, `const.py`) | Async httpx-style client pattern, 429/Retry-After handling, PnL endpoint constants |
| `owensy/MMM-eToro:node_helper.js` | `/trading/info/{env}/pnl` response shape (`clientPortfolio.positions`, `unrealizedPnL.pnL`), market-data instruments |
| `orkblutt/etoro-mcp:src/client/etoro-client.ts` | Demo/real path routing, header construction |
| `mvolli/etoro_v3:src/bot/api/client.py` | Production retry/backoff pattern against public API v1/v2 |
| `Menox10/Etoro-history-downloader:history_bitcoin.py` | Legacy candle.etoro.com endpoint |