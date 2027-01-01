# CHANGELOG - Bug Fix and Complete Tests

> The sections below dated 2026-07-08 are a historical record of the initial
> bug fix. Some artifacts mentioned there (`pytest.ini`, `requirements.txt`)
> no longer exist: the pytest configuration now lives in `pyproject.toml` and
> dependencies are declared there as well. See the latest entry at the bottom.

## 🔧 Changes Made

### 1. Fix for the `RelatedObjectDoesNotExist` Bug

#### File: `trading_accounts/models.py`
```python
# BEFORE (❌ Raised RelatedObjectDoesNotExist)
def clean(self) -> None:
    if not self.user:  # ← Accessed the getter that raised the exception
        raise ValidationError("...")

# AFTER (✅ Checks the ID instead of the object)
def clean(self) -> None:
    if not self.user_id:  # ← Checks the ID directly
        raise ValidationError("L'utilisateur est obligatoire.")
    if TradingAccount.objects.filter(...).exclude(pk=self.pk).exists():
        raise ValidationError(...)
```

**Impact**: Model validation no longer raises RelatedObjectDoesNotExist

---

#### File: `trading_accounts/views.py`
```python
# BEFORE (❌ Raised exception during is_valid())
class TradingAccountCreateView(LoginRequiredMixin, CreateView):
    def form_valid(self, form):
        form.instance.user = self.request.user  # ← Too late, after validation
        form.instance.full_clean()
        return super().form_valid(form)

# AFTER (✅ Assigns before validation)
class TradingAccountCreateView(LoginRequiredMixin, CreateView):
    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        if self.request.method in ['POST', 'PUT']:
            kwargs['instance'] = TradingAccount(user=self.request.user)
        return kwargs
```

**Impact**: The user is assigned BEFORE form validation

---

#### File: `trading_accounts/admin.py`
```python
# BEFORE (❌ Called super().save_model() twice)
def save_model(self, request, obj, form, change):
    if not change:
        obj.user = request.user
    super().save_model(request, obj, form, change)  # ← 1st save
    obj.full_clean()
    super().save_model(request, obj, form, change)  # ← 2nd save

# AFTER (✅ Validates before saving)
def save_model(self, request, obj, form, change):
    if not change:
        obj.user = request.user
    obj.full_clean()  # ← Validate first
    super().save_model(request, obj, form, change)  # ← Single save
```

**Impact**: Validation is complete, no double save

---

#### File: `trading_accounts/admin.py` (fieldsets)
```python
# BEFORE
fieldsets = (
    ('Compte', {
        'fields': ('user', 'name', 'platform')  # ← user was visible
    }),
    ...
)

# AFTER
fieldsets = (
    ('Compte', {
        'fields': ('name', 'platform')  # ← user auto-assigned (hidden)
    }),
    ...
)
```

**Impact**: The admin interface is simpler, user is auto-assigned

---

### 2. Complete Unit Tests

#### File: `trading_accounts/tests.py` (created/improved)

**New test classes**:

1. **TradingPlatformTestCase** (4 tests)
   - Creation, uniqueness validation, defaults

2. **TradingAccountTestCase** (8 tests)
   - Creation, uniqueness, per-user isolation, update
   - **Critical test**: `test_account_without_user_raises_error` ← Validates the bug fix

3. **TradingAccountViewsTestCase** (11 tests)
   - Authentication, CRUD operations, isolation, permissions
   - **Critical tests**:
     - `test_create_account_auto_assigns_user` ← Auto-assignment
     - `test_list_view_shows_only_user_accounts` ← Isolation
     - `test_user_cannot_access_other_users_accounts` ← Security

**Total**: 23 tests | **Coverage**: 94% | **Duration**: ~11 seconds

---

#### File: `pytest.ini` (created)
```ini
[pytest]
DJANGO_SETTINGS_MODULE = portfolio.settings
python_files = tests.py test_*.py *_tests.py
```

**Impact**: Correct pytest-django configuration to run the tests

---

#### File: `requirements.txt` (updated)
```
Django==4.2.11
python-dotenv==1.0.0
pytest==7.4.3
pytest-django==4.7.0
pytest-cov==4.1.0
```

**Impact**: Test dependencies are installable

---

## 📊 Results

### Before the changes
```
❌ RelatedObjectDoesNotExist at /admin/trading_accounts/tradingaccount/add/
❌ TradingAccount has no user.
❌ 0 tests
```

### After the changes
```
✅ Admin works correctly
✅ All accounts created with auto-assigned user
✅ 23/23 tests pass
✅ 94% coverage (target: 90%+)
```

---

## 🚀 Usage

### Run the tests
```bash
uv run python manage.py test trading_accounts
```

### Coverage report
```bash
uv run --with pytest --with pytest-django --with pytest-cov \
  python -m pytest trading_accounts/tests.py --cov=trading_accounts --cov-report=html
# See htmlcov/index.html
```

### Test the admin manually
```bash
python manage.py runserver
# http://localhost:8000/admin/
# Log in with the account created by the /setup/ wizard
# Create a new trading account → Works! ✅
```

---

## ✅ Validation Checklist

- [x] `RelatedObjectDoesNotExist` bug fixed
- [x] User auto-assigned on creation (view)
- [x] User auto-assigned on creation (admin)
- [x] Validation before save
- [x] 23 unit tests
- [x] 94% code coverage
- [x] 100% model coverage
- [x] Security: per-user isolation validated
- [x] Authentication on all views
- [x] Django check with no errors

---

## 📚 Documentation

- `TESTS_REPORT.md` - Detailed test report
- `TRADING_ACCOUNTS_DOC.md` - Feature usage guide
- `trading_accounts/tests.py` - Test source code (99% file coverage)

---

**Date**: 2026-07-08
**Version**: 1.0
**Status**: ✅ COMPLETE AND TESTED

---

## Test suite update — 2026-12-06

The suite has been extended to cover the authentication views, model/database
constraints, admin behaviors, cross-user access, and initialization scripts.

- 47 tests pass.
- 94% coverage of production code measured across the apps and scripts.
- Command: `python -m pytest -q`
- Coverage: `python -m pytest --cov=accounts --cov=trading_accounts --cov=setup_admin --cov=setup_platforms --cov-report=term-missing`

The detailed report and Django checks are documented in
`TESTS_REPORT.md`.

## Test suite update — 2026-12-19

The suite has been extended again to cover the first-launch setup wizard,
the master key manager, the single-page account management view, broker
login challenges (2FA, SMS, in-app, captcha), eToro integration, cash
movement classification and the sync worker.

- 170 tests pass with Django 5.2.20 and Python 3.14.
- `manage.py check` and `makemigrations --check --dry-run` report no issues.
- Command: `uv run python manage.py test`

The detailed report is documented in `TESTS_REPORT.md`.

## Test suite update — 2026-12-21

New feature: per-portfolio cash movement history page
(`/portfolios/<id>/cash/`, `PortfolioCashMovementsView`).

- 12 new tests in `trading_accounts.tests.PortfolioCashMovementsViewTests`
  covering access control (200 for the owner, 404 for another user's
  portfolio, login redirect), portfolio scoping, category/amount
  rendering, instrument name resolution via the matching transaction
  (`broker_transaction_id == broker_movement_id`), the instrument filter
  (resolved name with description fallback), `date_from`/`date_to`
  filters, invalid-date error handling, pagination at 50 rows, and the
  "Cash" button on the account list.
- Command: `.venv/bin/python manage.py test trading_accounts`
- Result: 160 tests pass.

## Test suite update — 2026-12-21

New feature: per-portfolio positions page
(`/portfolios/<id>/positions/`, `PortfolioPositionsView`), reusing the
global positions template with a portfolio-scoped queryset and cash
group limited to the portfolio's account. The account list now shows a
"Positions" button on each portfolio row, and the position table's
"Compte" column displays the broker (`platform_name`) instead of the
account name.

- 6 new tests in `trading_accounts.tests.PortfolioPositionsViewTests`
  covering portfolio scoping of positions, 404 for another user's
  portfolio, login redirect, cash group limited to the portfolio's
  account balances, broker/portfolio name rendering, and the "Positions"
  button on the account list.
- Command: `.venv/bin/python manage.py test trading_accounts`
- Result: 196 tests pass.

## Test suite update — 2026-12-21 (orders)

New feature: per-portfolio open orders page
(`/portfolios/<id>/orders/`, `PortfolioOrdersView`) backed by the new
`BrokerOrder` model, synced from Bourse Direct via the WebSocket order
stream (`sync_orders` service, `Kind.ORDER` sync job, "Synchroniser les
ordres" action on the management page). The account list shows an
"Ordres" button next to "Cash" on each portfolio row.

- 27 new tests across `BrokerOrderModelTests`, `BrokerOrderSyncTests`,
  `PortfolioOrdersViewTests`, `SyncJobOrderWorkerTests` and
  `BrokerAccountManageOrdersActionTests`, covering the open-status
  classification (`is_open_order_status`), order upsert on
  `(portfolio, broker_order_id)`, portfolio scoping and 404 for another
  user's portfolio, open-only filtering, the sync job worker, and the
  management-page action (Bourse Direct only). All broker interactions
  use mocks/fakes; no real broker calls.
- Command: `.venv/bin/python manage.py test trading_accounts`
- Result: 196 tests pass (includes the positions-page tests above).

## Test suite update — 2026-12-21 (Bourse Direct positions sync)

New feature: Bourse Direct positions synchronization. `sync_positions()`
now dispatches Bourse Direct accounts to `sync_boursedirect_positions()`,
which authenticates (2FA challenge supported, same session pattern as
orders) and fetches each portfolio's positions over the connector's
portfolio WebSocket (`list_positions`). Positions are upserted into
`Position` on `(portfolio, broker_position_id)` and stale rows are
deleted. The management page gains a "Synchroniser les positions" action
(Bourse Direct only, `can_sync_positions` flag).

- 15 new tests in `BourseDirectPositionsSyncTests` and
  `BrokerAccountManagePositionsActionTests` covering dispatch, field
  mapping, upsert/delete semantics, zero-quantity and identifier-less
  skips, the `isin-market-currency` fallback, progress reporting, the 2FA
  challenge path, error wrapping, Degiro path isolation, and the UI
  action/button. All broker interactions use mocks/fakes.
- Command: `.venv/bin/python manage.py test trading_accounts`
- Result: 211 tests pass.

## Test suite update — 2026-12-21 (Bourse Direct transactions sync + sync-mode capabilities)

New feature: Bourse Direct transaction synchronization (full and
incremental) and capability-driven sync buttons.

- Contract: `Capabilities` gains `transaction_sync_modes` (default
  `("full", "incremental")`), letting connectors declare which
  transaction sync modes they support.
- Connector `boursedirect_api`: `list_transactions`/`stream_orders`
  accept client-side `from_date`/`to_date` filters (BD pushes the full
  history over Socket.IO; orders are kept when any trade falls in the
  window and their `trades` list is trimmed to it). `BourseDirectClient`
  declares both sync modes.
- App: `sync_transactions()` dispatches Bourse Direct accounts to
  `_sync_boursedirect_transactions()` (login + 2FA challenge like
  orders/positions; one `TradingTransaction` per execution keyed by
  `<order uuid>:<index>`; instruments upserted on ISIN with uuid
  fallback). Views, admin and templates now gate the full/incremental
  buttons on `transaction_sync_modes` instead of hardcoded platform
  checks (eToro keeps both buttons despite its capabilities fallback).
  Admin BD sync routes through the sync job queue (BD has no session).

- 15 new tests: `BourseDirectTransactionSyncTests` (9) and
  `CapabilityDrivenSyncButtonsTests` (6); the old
  `test_sync_rejects_bourse_direct_until_connector_supports_transactions`
  was removed. Connector suites: contract 28 passed, boursedirect_api
  93 passed (6 new filtering/capabilities tests). All broker
  interactions use mocks/fakes; no real broker calls.
- Command: `uv run python manage.py test trading_accounts`
- Result: 225 tests pass.

## Test suite update — 2026-12-21 (Degiro open orders sync)

New feature: Degiro open-order synchronization. `sync_orders()` now
accepts Degiro accounts in addition to Bourse Direct: it fetches the
`orders` section of `v5/update` via the connector's `get_open_orders()`
(with product enrichment and best-effort exchange dictionary for the MIC)
and upserts `BrokerOrder` rows on `(portfolio, broker_order_id)`. The
section only lists currently open orders, so stored orders missing from
the snapshot are deleted (executed/cancelled elsewhere). Status is stored
as `"open"` with `is_open=True`. The management page "Synchroniser les
ordres" button is now shown for Degiro accounts too.

- 9 new tests in `DegiroOrderSyncTests` (full field mapping, MIC
  resolution, idempotent upsert, snapshot deletion, id-less skip, 2FA
  challenge, DegiroError and network error wrapping, progress reporting);
  `test_sync_orders_rejects_unsupported_platform` and
  `test_manage_page_hides_orders_button_for_other_platforms` switched
  from Degiro to eToro, plus a new Degiro button test. Connector
  `Order.from_dict` also accepts snake_case keys as a fallback.
- Command: `uv run python manage.py test`
- Result: 262 tests pass.

## Test suite update — 2026-12-21 (Bourse Direct unified sync pipeline)

New feature: Bourse Direct account synchronization now mirrors Degiro.
The management page shows only the two sync buttons (full/incremental)
for BD accounts — the dedicated "Synchroniser les ordres" and
"Synchroniser les positions" buttons are gone (the POST actions remain
for programmatic/admin use). When a BD transaction sync job runs, the
worker chains the remaining steps: positions, transactions, then open
orders (`sync_orders`) and the aggregate cash balance
(`sync_boursedirect_cash`, new in `broker_service.py`). The cash step
stores `get_balance()`'s aggregate valuation under the currency derived
from the portfolio id suffix (fallback `TOTAL`); BD exposes no
per-currency breakdown and no per-movement cash endpoint, so no
`CashMovementRecord` rows are created. Orders and cash are best-effort
steps: a failure is logged and the job still succeeds, while
transactions/positions failures remain blocking.

- 7 new tests: `BourseDirectPipelineWorkerTests` (4: step order,
  best-effort orders/cash, blocking transaction failure, Degiro
  unchanged) and `BourseDirectCashSyncTests` (3: derived currency,
  TOTAL fallback, missing balance). Two button tests updated to assert
  the orders/positions buttons are hidden for BD.
- Command: `uv run python manage.py test trading_accounts`
- Result: 242 tests pass.

## Test suite update — 2026-12-22 (Bourse Direct 2FA resume)

Bug fix: resuming a Bourse Direct sync job after a 2FA challenge was
broken. `SyncJobProgressView.post` routed every platform through
`login_to_broker` (Degiro-only), and the worker never forwarded
`challenge_state`/`code`/`method` to the BD sync functions, so the
submitted TOTP code never reached BD's validate-totp endpoint.

Fix: the view now stores the code encrypted on the job
(`TradingAccountSyncJob.pending_auth_code`, migration 0004), clears the
challenge and re-queues the job for BD; the worker forwards
`challenge_state`/`code`/`method` (keyword-only) to `sync_positions`,
`sync_transactions`, `sync_orders` and `sync_boursedirect_cash`, which
resume via `login_with_2fa` with domain-validated cookie re-injection.
`_async_fetch_boursedirect_transactions` and `_async_fetch_boursedirect_balance`
gained the same resume branch as orders/positions. The connection test
routes BD through `discover_boursedirect_portfolios`.

- 9 new tests: `BourseDirect2FAResumeTests` (view dispatch without
  `login_to_broker`, encrypted code storage, worker forwarding,
  `login_with_2fa` resume for positions/transactions/orders/cash, wrong
  code error, foreign-domain cookie rejection).
- Command: `.venv/bin/python manage.py test`
- Result: 278 tests pass.

## Test suite update — 2026-12-22 (Bourse Direct session reuse)

Improvement: Bourse Direct sync functions now reuse the saved session
instead of re-authenticating on every request. The connector persists
authenticated cookies in the OS keyring (envelope-encrypted); the app
previously overrode `_save_session` with a no-op, so no session was ever
stored and every sync triggered a full login + 2FA prompt.

Fix: removed the `_save_session` override from all 5 BD functions
(discovery, transactions, orders, positions, balance) and added
`_restore_boursedirect_session`, which restores the saved cookies and
verifies them via `/hub/auth/verify` before falling back to a fresh login.
When the session is still valid, the TOTP prompt is skipped entirely.

- No new tests (existing 278 tests pass unchanged; the session restore
  path is exercised by the existing mock-based tests which return
  `{"valid": True}` from `verify_session`).
- Command: `.venv/bin/python manage.py test`
- Result: 278 tests pass.

## Test suite update — 2026-12-22 (BD session diagnostics)

Diagnostics: session-restore failures were logged at DEBUG level (invisible
by default), making it impossible to tell why Bourse Direct kept prompting
for TOTP. `_restore_boursedirect_session` now logs each failure path at
WARNING with its reason (no saved session / restore error / verify error /
verify rejected), and `_save_session` is wrapped in all 5 BD functions to
log keyring persistence failures at WARNING (a failed save means the session
is never reused). No behavior change; 278 tests pass.

## Test suite update — 2026-12-22 (BD WAF cookie refresh before verify)

Fix: `/hub/auth/verify` returned 403 after session restore because the
Bourse Direct WAF refuses auth-endpoint POSTs without the fingerprint
cookies set when the login page is fetched. `_restore_boursedirect_session`
now calls `client._prepare_login()` (best-effort, WARNING on failure) after
`restore_session()` and before `verify_session()`, mirroring what the
connector does before a fresh login. 40 BD tests pass.

## Test suite update — 2026-12-21 (BD resume: single-use code + real /verify shape)

Three fixes for the Bourse Direct TOTP loop, each with a regression test:

1. **View keeps challenge_state** (`views.py`): the BD branch of
   `SyncJobProgressView.post` used to clear `challenge_state` when storing
   the submitted code, so the worker built no `challenge_kwargs` and re-ran
   a full login (fresh TOTP prompt) instead of resuming via
   `login_with_2fa`. The worker now clears the consumed challenge after a
   successful resume.
2. **Single-use TOTP code** (`sync_jobs.py`): a resumed full sync forwarded
   `challenge_kwargs` to all four BD calls; the first (positions) consumed
   the code and the rest got 403 from `validate-totp`. Later calls now
   resume via the saved session.
3. **Real /verify response shape** (`broker_service.py`): the server answers
   a valid session with `{"redirect": "/fr/page/inventaire"}`, not
   `{"valid": True}` (the connector's mocked shape). The restore check now
   accepts a redirect to the authenticated area and only rejects an
   explicit `valid: false` or a redirect to the login page. The verify
   failure log also captures the response body (WAF HTML vs backend JSON).

New test class `BourseDirectSessionRestoreTests` (5 tests) plus updated
worker tests in `BourseDirect2FAResumeTests`.
