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
