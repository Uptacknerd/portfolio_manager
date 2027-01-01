# Trading Account Management

## 📋 Overview

The trading account management application lets users configure their accounts with various brokers (Degiro, eToro, Bourse Direct, etc.), synchronize their positions, transactions and cash movements, and view their data locally.

**URL**: `/broker-accounts/`

## 🎯 Features

### 1. **View accounts** (READ)
- List of all the user's accounts
- Displays: Name, Platform, Status (Active/Inactive), Creation date
- Responsive table with actions

**URL**: `/broker-accounts/`

### 2. **Create a new account** (CREATE)
- Simple form with 3 fields:
  - **Account name**: Free text (e.g. "My Degiro", "Trading Pro")
  - **Platform**: Selection among the available platforms
  - **Status**: "Account active" checkbox
- Validation: Two accounts with the same name on the same platform are not allowed

**URL**: `/trading-accounts/create/`

### 3. **Edit an account** (UPDATE)
- Done from the single management page (see below)
- Allows changing:
  - Account name
  - Platform
  - Status (Active/Inactive)
- Full validation

**URL**: `/trading-accounts/<id>/manage/` (action `save_account`)

### 4. **Delete an account** (DELETE)
- Confirmation page with a warning
- Shows the account details before deletion
- Irreversible action

**URL**: `/trading-accounts/<id>/delete/`

### 5. **Broker credentials and session**
- Username, password and session token encrypted (Fernet) in the database
- Credentials are edited on the single management page:
  `/trading-accounts/<id>/manage/` (action `save_credentials`)
- Broker login (2FA TOTP, SMS, in-app, captcha) is triggered from the same
  page via the connection test (action `test_connection`); the challenge is
  answered inline and its state is kept encrypted in the session
- The session is reused as long as it is valid; automatic re-login if rejected

### 6. **Portfolio discovery**
- Degiro: a broker account can contain several portfolios; discovery
  (management page, action `discover`) fetches them and creates a
  `TradingPortfolio` for each broker portfolio.
- eToro: authentication via API keys (API key + user key).

### 7. **Synchronization**
Three types of tasks, run in the background (in-process worker) with a
dedicated progress page:

All sync actions are triggered from the management page
(`/trading-accounts/<id>/manage/`) and run in the background:

| Task | Action | Effect |
|---|---|---|
| Full transactions | `sync_full` | Refreshes positions, cash balances and instrument reference, then downloads the entire transaction history (bounded by the snapshot date). For Bourse Direct accounts, the worker additionally chains the open-orders sync and the aggregate cash balance sync (best-effort steps) |
| Incremental transactions | `sync_incremental` | Refreshes positions, then transactions and cash movements since the last known movement (since the epoch if the database is empty). For Bourse Direct accounts, the worker additionally chains the open-orders sync and the aggregate cash balance sync (best-effort steps) |
| Orders (Degiro, Bourse Direct) | `sync_orders` | Downloads the open orders of the portfolio: Degiro via the `orders` section of `v5/update` (`get_open_orders`), Bourse Direct via the WebSocket order stream; upserts them (`BrokerOrder`). Kept for programmatic/admin use; the management page only exposes it for Degiro (Bourse Direct orders are synced inside the transaction pipeline) |
| Positions (Bourse Direct) | `sync_positions` | Logs in and fetches each portfolio's positions over the portfolio WebSocket (`list_positions`), upserting them into `Position`. Kept for programmatic/admin use; the management page no longer exposes a dedicated button (Bourse Direct positions are synced inside the transaction pipeline) |

The transaction sync buttons are driven by the connector capabilities
(`Capabilities.transaction_sync_modes`): a mode is hidden/disabled only when
the capabilities were read successfully and lack that mode. When the client
cannot be instantiated without credentials (eToro), the modes are treated as
unknown and both buttons stay enabled. Bourse Direct transaction sync logs in
with the 2FA challenge flow inside the sync worker (no stored session).

The transaction sync URLs remain available for programmatic use, but the UI
goes through the management page.

**2FA challenge resume (Bourse Direct)**: when a BD sync job hits a 2FA
challenge, the job is parked in `AWAITING_AUTH` with the challenge state
(cookies) and the active methods. Submitting the code on the progress page
does **not** go through `login_to_broker` (which builds a Degiro client):
the view stores the code encrypted on the job
(`TradingAccountSyncJob.pending_auth_code`, migration 0004), clears the
challenge and re-queues the job. The worker then forwards
`challenge_state`/`code`/`method` (keyword-only) to the BD sync functions,
which re-inject the domain-validated cookies and resume the session via
`login_with_2fa`. The consumed code is wiped from the job after success.
The connection test on the management page routes BD through
`discover_boursedirect_portfolios`, which handles the same resume path.

**Session reuse (Bourse Direct)**: the connector persists the authenticated
cookies in the OS keyring (envelope-encrypted via `encrypt_for_keyring` /
`decrypt_from_keyring`). Before each login, the sync functions call
`_restore_boursedirect_session`, which restores the saved cookies and
verifies them via `/hub/auth/verify`. When the session is still valid, the
full login + 2FA flow is skipped entirely — no TOTP prompt. The session is
saved automatically after a successful login or 2FA validation (the
connector's `_save_session` is no longer overridden).

**Progress page** (`/sync-jobs/<id>/`): spinner, progress bar and
checklist of steps (Login → Positions → Download → Transactions →
Cash movements → Instruments → Done). The current step is polled every
1.2 s via `/sync-jobs/<id>/status/` (JSON), so the user sees the sync
advance even when a step is slow.

### 8. **Transactions and cash movements**
- **Trading transactions** (`TradingTransaction`): buys, sells, dividends,
  cash-in/out, with currency, fees and exchange rates.
- **Cash movements** (`CashMovementRecord`): Degiro ledger
  (`accountoverview`). Movements carry no numeric type: their
  category (dividend, dividend tax, cash-in, cash-out, fee, interest,
  FX) is inferred from the **multilingual description** by the connector
  (`degiro_api.cash_classification`). Amounts are converted into the account's
  base currency using Degiro FX rates. Internal sweeps are not
  stored. Idempotent upsert on the broker identifier.
- **Instrument reference** (`BrokerInstrument`): global table mapping
  the broker's instrument identifier (scoped per platform) to the name,
  ticker, ISIN, currency, and market (name, MIC code, country) resolved via the
  Degiro exchange dictionary. Fed by both position **and** transaction
  syncs.
- The transaction pages display the **instrument name** (with fallback to
  the broker identifier) and the market.
- **Cash movement history** (`/portfolios/<id>/cash/`,
  `PortfolioCashMovementsView`): per-portfolio page listing every stored
  `CashMovementRecord` (date, category, description, signed amount with
  currency, and base-currency amount when available), ordered by most
  recent first and paginated at 50 rows. Cash movements carry no
  instrument field: the instrument name is resolved in cascade via
  `TradingTransaction.broker_transaction_id == CashMovementRecord.broker_movement_id`
  (the Degiro connector documents that a cash movement id matches the
  corresponding transaction id) then `BrokerInstrument` on
  (platform, broker_instrument_id). Filters: free-text `instrument`
  (matches the resolved instrument name, falling back to the movement
  description) and `date_from`/`date_to` on the movement date. A "Cash"
  button next to "Transactions" on the account list links to the page.
- **Bourse Direct positions**: `sync_positions()` dispatches Bourse
  accounts to `sync_boursedirect_positions()`, which authenticates over
  the same session pattern as orders (2FA challenge supported) and calls
  the connector's WebSocket `list_positions(portfolio_id)`. Positions are
  upserted on `(portfolio, broker_position_id)` (the payload `key`, with
  an `isin-market-currency` fallback); positions no longer returned by
  the broker are deleted. The management page no longer exposes a
  dedicated positions button: Bourse Direct positions are refreshed by
  the transaction sync pipeline.
- **Bourse Direct transactions**: `sync_transactions()` dispatches Bourse
  accounts to `_sync_boursedirect_transactions()`, which logs in (2FA
  challenge supported, cookies re-injected by the sync worker) and calls the
  connector's `list_transactions(portfolio_id, from_date, to_date)` with
  client-side date filtering. Each order execution (`Trade`) becomes one
  `TradingTransaction` keyed by `<order uuid>:<index>`; instruments are
  upserted on `(platform, broker_instrument_id)` (the ISIN, with the order
  uuid as fallback). Full sync starts at the epoch; incremental sync starts
  at the latest known transaction/cash-movement date.
- **Open orders** (`BrokerOrder`, Degiro and Bourse Direct): Bourse Direct
  orders are fetched from the broker's WebSocket order stream
  (`order.snapshot` / `order.update` events); Degiro orders come from the
  `orders` section of `v5/update` (`get_open_orders`, open orders only —
  an order disappears once executed or cancelled, and stored orders missing
  from the snapshot are deleted). Both are upserted on
  `(portfolio, broker_order_id)`.
  The status is classified with `is_open_order_status()`: statuses ending
  in `.filled`/`.cancel` are terminal, unknown statuses stay open so
  in-progress orders are never hidden. The **orders page**
  (`/portfolios/<id>/orders/`, `PortfolioOrdersView`) lists the open
  orders of a portfolio (side, type, status, instrument, quantities,
  prices, dates), ordered by creation date descending and paginated at
  50 rows. An "Ordres" button next to "Cash" on the account list links
  to the page; the management page offers a "Synchroniser les ordres"
  action for Degiro accounts only (Bourse Direct orders are synced inside
  the transaction pipeline).
- **Bourse Direct cash**: `sync_boursedirect_cash()` logs in and calls the
  connector's `get_balance(portfolio_id)`, which reports a single aggregate
  balance (no per-currency breakdown, no per-movement cash flows — the
  connector's `cash` capability stays `False`). The cash valuation is stored
  in `TradingAccount.cash_balances` under the currency derived from the
  portfolio id suffix (three trailing uppercase letters, e.g.
  `508TI00012345678EUR` → `EUR`), or under `TOTAL` when the suffix is not a
  currency code. No `CashMovementRecord` rows are created for Bourse
  Direct: the broker provides no cash-movement endpoint. The step runs as
  the last (best-effort) stage of the Bourse Direct transaction pipeline.
  **Discovery (2026-12-21, not implemented yet)**: the account history is
  available as HTML on the « Historique de compte » page
  (`/fr/page/inventaire?ong=3&nc=<N>`, script `compteInventaire.js`). The
  `nc` parameter selects the account via a dropdown whose option labels
  contain the `broker_portfolio_id` (e.g. `508TI00087654321EUR … (Compte
  Titre ordinaire)` → `nc=2`). The table `#histoCompte table.datas` lists
  operations: Date opération | Date affectation | Libellé (link
  `fiche-valeur.php?val=<ticker>&pl=<N>&nc=<N>`) | Opération (free-text
  label: « VENTE ETRANGER », « CONSERV ETG 2026T3 » custody fees,
  dividends…) | Quantité | Cours | Montant net. French number formats
  (`188,9357 €`, `1 502,98 €`, `--` = absent). This page is the candidate
  source for Bourse Direct cash movements and dividends; retrieval will go
  through HTML parsing (no JSON API known). The history appears to cover
  the last 23 rolling months (to confirm, per the activity-history download
  page). See TODO.md section 3.2 for the implementation notes.

## 🔧 Technical Architecture

### Django Models

#### `TradingAccount`
```python
class TradingAccount(models.Model):
    user = ForeignKey(User)                  # Account owner
    name = CharField(max_length=100)         # Account name
    platform = CharField(choices=...)        # Platform (setup_platforms)
    is_active = BooleanField(default=True)
    # Credentials and session encrypted (Fernet)
    _broker_username, _broker_password, _session_token
    session_expires_at = DateTimeField(null=True)
    last_sync_at = DateTimeField(null=True)
    cash_balances = JSONField(default=dict)  # Balances per currency
    portfolio_snapshot_at = DateTimeField(null=True)
```

#### `TradingPortfolio`
Broker portfolio held within an account (Degiro: several per account).
Unique on `(account, broker_portfolio_id)`.

#### `Position`
Held position, synchronized from the broker. Upsert on
`broker_position_id`.

#### `TradingTransaction`
Trading transaction (BUY/SELL/DIVIDEND/CASHIN/CASHOUT/OTHER), upsert on
`broker_transaction_id`.

#### `CashMovementRecord`
Normalized cash movement (DIVIDEND, DIVIDEND_TAX, CASHIN, CASHOUT, FEE,
INTEREST, FX, UNKNOWN). Upsert on `(portfolio, broker_movement_id)`.
Keeps the signed amount in the original currency **and** converted into the
base currency (`amount_in_base`, null if the rate is unavailable).

#### `BrokerOrder`
Broker order (Degiro and Bourse Direct). Upsert on
`(portfolio, broker_order_id)`. Fields: side (BUY/SELL), type, raw status,
`is_open` flag (indexed), instrument name/ISIN/ticker/currency/MIC,
asked/left/traded quantities, limit/stop/execution prices, settlement and
creation/validity/execution dates. `is_open_order_status()` classifies a
raw status as open or terminal; Degiro orders are stored with status
`"open"` (the `v5/update` section only lists open orders).

#### `BrokerInstrument`
Global instrument reference, scoped per broker:
unique on `(platform, broker_instrument_id)`. Fields: `name`, `ticker`,
`isin`, `currency`, `market_name`, `market_mic`, `market_country`.

#### `TradingAccountSyncJob`
Background synchronization task:
- `kind`: positions / full transactions / incremental transactions / orders
- `status`: pending, running, authentication required, completed, failed
- `stage`: current step shown in the progress checklist
- `progress_percent`, `progress_message`, counters, authentication challenge
  (encrypted state)

### Views (Class-Based Views)

- **Account CRUD**: `TradingAccountListView`, `TradingAccountCreateView`,
  `TradingAccountDeleteView`
- **Broker management**: `BrokerAccountManageView` (single page: information,
  credentials, connection test, portfolio discovery, sync — POST actions
  `save_account`, `save_credentials`, `test_connection`, `discover`,
  `sync_full`, `sync_incremental`)
- **Sync**: `BrokerTransactionSyncView`,
  `FullBrokerTransactionSyncView`, `SyncJobProgressView`, `SyncJobStatusView`
- **Browsing**: `AllPositionsView`, `AllTransactionsView`,
  `PortfolioTransactionsView`, `PortfolioOrdersView`, `CurrencyChartsView`

All views inherit from `LoginRequiredMixin` to secure access.

### Synchronization worker

`sync_jobs.py` runs tasks in a `ThreadPoolExecutor` (2 workers).
Each step transition is persisted on the job, which feeds the progress
page. The service layer (`broker_service.py`) reports progress of the
persistence steps via a callback (`download`, `transactions`,
`cash_movements`, `instruments`).

### Django Admin

Accounts and platforms are managed in the Django admin:

- **URL**: `/admin/trading_accounts/`
- Superusers can see all accounts
- Regular users only see their own accounts
- Custom interface with filters and search

## 🚀 Usage

### To synchronize a Degiro account

1. Open the management page `/trading-accounts/<id>/manage/`
2. Enter the broker credentials and test the connection (2FA if requested)
3. Run portfolio discovery
4. Run **Full transactions** (refreshes positions, cash and instrument
   reference, then downloads the transaction history)

### To browse transactions

- All transactions: `/transactions/`
- Transactions of a portfolio: `/portfolios/<id>/transactions/`
- The filter accepts the instrument name or its broker identifier

## 🔐 Security

- ✅ Authentication required (`LoginRequiredMixin`)
- ✅ Per-user isolation (each user only sees their own accounts)
- ✅ Broker credentials encrypted (Fernet, master key: `BROKER_ENCRYPTION_KEY` or key file created on first launch — see README "Encryption master key")
- ✅ Fernet envelope on data stored in the OS keyring (keyring)
- ✅ Django `SECRET_KEY` derived from the master key file (PBKDF2)
- ✅ Authentication challenge state encrypted on the sync job
- ✅ CSRF protection on all forms (`{% csrf_token %}`)
- ✅ Server-side data validation
- ✅ Irreversible deletion with confirmation
- ✅ Admin panel filtered per user (non-superusers)

## 🧪 Tests

```bash
# Django application (models, views, services, worker)
uv run python manage.py test trading_accounts

# Degiro connector (API client, cash movement classification)
uv run --with pytest --with pytest-asyncio python -m pytest \
  packages/connectors/degiro_api/tests/ -q
```

## 🔗 URLs

| Route | Description |
|-------|-------------|
| `/broker-accounts/` | Account list |
| `/trading-accounts/create/` | Create an account |
| `/trading-accounts/<id>/manage/` | Single management page (edit, credentials, connection test, discovery, sync) |
| `/trading-accounts/<id>/delete/` | Delete an account |
| `/trading-accounts/<id>/transactions-sync/incremental/` | Incremental sync (programmatic) |
| `/trading-accounts/<id>/transactions-sync/full/` | Full sync (programmatic) |
| `/sync-jobs/<id>/` | Sync progress page |
| `/sync-jobs/<id>/status/` | JSON status (polling) |
| `/positions/` | Position list |
| `/transactions/` | Transaction list |
| `/trading-accounts/<id>/transactions/` | Account transactions (redirects to its portfolio) |
| `/portfolios/<id>/transactions/` | Portfolio transactions |
| `/portfolios/<id>/cash/` | Portfolio cash movement history |
| `/portfolios/<id>/orders/` | Portfolio open orders (Degiro, Bourse Direct) |
| `/portfolios/<id>/positions/` | Portfolio positions (scoped position list) |
| `/charts/` | Currency trend charts |

## 📚 Related documentation

- [README.md](README.md) — installation and getting started
- [packages/connectors/degiro_api/README.md](packages/connectors/degiro_api/README.md) — Degiro connector
- [packages/connectors/degiro_api/API.md](packages/connectors/degiro_api/API.md) — Degiro endpoints reference
  (including multilingual classification of cash movements and the
  exchange dictionary)

---

**Created**: 2026-07-08 · **Updated**: 2026-12-19
