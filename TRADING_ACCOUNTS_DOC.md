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
| Full transactions | `sync_full` | Refreshes positions, cash balances and instrument reference, then downloads the entire transaction history (bounded by the snapshot date) |
| Incremental transactions | `sync_incremental` | Refreshes positions, then transactions and cash movements since the last known movement (since the epoch if the database is empty) |

The transaction sync URLs remain available for programmatic use, but the UI
goes through the management page.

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

#### `BrokerInstrument`
Global instrument reference, scoped per broker:
unique on `(platform, broker_instrument_id)`. Fields: `name`, `ticker`,
`isin`, `currency`, `market_name`, `market_mic`, `market_country`.

#### `TradingAccountSyncJob`
Background synchronization task:
- `kind`: positions / full transactions / incremental transactions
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
  `PortfolioTransactionsView`, `CurrencyChartsView`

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
| `/charts/` | Currency trend charts |

## 📚 Related documentation

- [README.md](README.md) — installation and getting started
- [packages/connectors/degiro_api/README.md](packages/connectors/degiro_api/README.md) — Degiro connector
- [packages/connectors/degiro_api/API.md](packages/connectors/degiro_api/API.md) — Degiro endpoints reference
  (including multilingual classification of cash movements and the
  exchange dictionary)

---

**Created**: 2026-07-08 · **Updated**: 2026-12-19
