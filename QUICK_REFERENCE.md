# Quick Reference - Portfolio Manager

## 🚀 Quick Start

```bash
# Activate the environment
source venv/bin/activate

# Start the server
python manage.py runserver

# Login URL (after the /setup/ wizard created the admin account)
http://localhost:8000/login/

# Key URLs
http://localhost:8000/setup/               # First-launch setup wizard
http://localhost:8000/dashboard/           # Dashboard
http://localhost:8000/trading-accounts/    # Account management
```

## 📋 Key Conventions

| Aspect | Rule |
|--------|-------|
| **Type Hints** | Required for public functions |
| **Line Length** | Max 100 chars (Black formatter) |
| **Docstrings** | Google-style required |
| **Naming** | `snake_case` (functions), `PascalCase` (classes) |
| **Tests** | 90%+ coverage MINIMUM |
| **Imports** | stdlib → 3rd-party → local (isort) |
| **CRUD** | Use CBVs (ListView, CreateView, UpdateView, DeleteView) |

## 🗂️ Key Structure

```
portfolio/             # Django project (settings, urls, db)
accounts/              # Authentication app
├── views.py           # Login, logout, dashboard
├── setup_views.py     # First-launch setup wizard (/setup/)
├── middleware.py      # Setup-required redirect
└── tests.py
trading_accounts/      # Trading account management app
├── models.py          # TradingAccount, TradingPortfolio, Position,
│                      # TradingTransaction, CashMovementRecord,
│                      # BrokerInstrument, TradingAccountSyncJob
├── views.py           # CRUD + single management page + sync progress
├── broker_service.py  # Broker synchronization orchestration (service layer)
├── sync_jobs.py       # Background sync worker
├── encryption.py      # Fernet encryption of broker credentials
├── key_manager.py     # Master key (key file, first launch)
├── admin.py           # Admin interface
├── urls.py
└── tests.py
templates/             # Django templates (base, accounts, trading_accounts)
packages/connectors/   # Broker connectors (degiro_api, boursedirect_api,
                       # etoro_api, connector contract)
packages/collectors/   # Data collectors (investing_api)
```

## ⚙️ Essential Commands

> 💡 On first launch, the `/setup/` configuration wizard replaces the
> installation commands (migrations, admin account, platforms).

```bash
# Database
python manage.py makemigrations
python manage.py migrate

# Admin (optional — the /setup/ wizard does it for you)
python setup_admin.py
python manage.py changepassword admin
python manage.py createsuperuser

# Tests (90%+ target)
pytest --cov=. --cov-report=html

# Code Quality
black . --line-length 100      # Format
pylint **/*.py                  # Lint
isort .                        # Sort imports
```

## 🔐 Security

| ❌ Forbidden | ✅ Do Instead |
|-----------|-----------|
| API keys in code | Use `.env` |
| Passwords in git | .gitignore + env vars |
| Raw SQL queries | Django ORM exclusively |
| No validation | Django validators + ORM |
| Real API calls in tests | Mocks with `responses` |

## 🚫 Common Errors

| Problem | Solution |
|----------|----------|
| N+1 queries | `select_related()` / `prefetch_related()` |
| API rate limit | Implement `RateLimiter` |
| API calls fail without retry | Add `@retry` with backoff |
| Incomplete tests | Aim for 90%+ coverage |
| Secrets in Git | Use .env + .gitignore |

## 📚 Instruction Files

| File | Usage |
|---------|-------|
| `copilot-instructions.md` | GitHub Copilot root instructions |
| `.claude/agents/*.md` | Specialized agent definitions (coordinator, coder, tester, reviewer, security, researcher, code-organization) |
| `INSTRUCTIONS_GUIDE.md` | Guide on how to use them |

## 💡 Service pattern example

```python
# positions/services/portfolio_analyzer.py
class PortfolioAnalyzerService:
    """Centralized portfolio analysis."""
    
    def __init__(self, db_session=None, cache=None):
        self.db = db_session
        self.cache = cache
    
    def calculate_metrics(self, portfolio_id: int) -> dict:
        """Calculates ROI, Sharpe, drawdown."""
        # Business logic here
        return {
            'roi': 0.15,
            'sharpe_ratio': 1.2,
            'max_drawdown': -0.08
        }
```

## 🧪 Test pattern example

```python
# positions/tests/test_portfolio_analyzer.py
import pytest
from positions.services import PortfolioAnalyzerService

class TestPortfolioAnalyzer:
    @pytest.fixture
    def analyzer(self):
        return PortfolioAnalyzerService()
    
    def test_calculate_metrics(self, analyzer):
        """Test metrics calculation."""
        result = analyzer.calculate_metrics(portfolio_id=1)
        assert 'roi' in result
        assert -1.0 <= result['roi'] <= 10.0
```

## 🔌 API client pattern

```python
# packages/connectors/<broker>_api/ — implement the BrokerConnector contract
from connector import BrokerConnector

class MyBrokerConnector(BrokerConnector):
    async def login(self, credentials) -> LoginResult:
        """Authenticates and returns the session or a challenge."""
        ...

    async def get_positions(self) -> list:
        """Fetches open positions."""
        ...
```

## 🎯 Useful prompts

### Create a feature
```markdown
# Mode: code-strict + test-driven

I need [DESCRIPTION].

Requirements:
1. Complete code with type hints
2. Tests with 90%+ coverage
3. Google-style docstrings
```

### Integrate an API
```markdown
# Mode: integration

I need to integrate [API_NAME].

API: [URL]
Rate limit: [LIMITS]
Auth: [TYPE]

Requirements:
- Client class
- Rate limiting + retry
- Mock tests
- Secrets in .env
```

### Debug
```markdown
# Mode: debug

Error: [ERROR]
Stack trace: [TRACE]
Context: [CONTEXT]

Requirements:
- Root cause
- Proposed fix
- Prevention
```

## 📊 Progress Checklist

- [x] Authentication + first-launch setup wizard
- [x] Data models (accounts, portfolios, positions, transactions, cash movements)
- [x] Frontend visualization (lists, charts, sync progress)
- [x] Broker connectors: Degiro, Bourse Direct, eToro
- [ ] REST API
- [ ] LLM-powered analyses

## 🔗 Resources

- Django: https://docs.djangoproject.com/
- DRF: https://www.django-rest-framework.org/
- Pytest: https://docs.pytest.org/
- Black: https://black.readthedocs.io/

---

**Version**: 1.1 | **Date**: 2026-12-19
