# Quick Reference - Portfolio Manager

## 🚀 Quick Start

```bash
# Activate the environment
source venv/bin/activate

# Start the server
python manage.py runserver

# Login URL
http://localhost:8000/login/
Credentials: admin / admin

# New URLs ✨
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
positions/
├── models.py          # ORM models
├── views.py           # Django views
├── services/          # Business logic (Service Layer)
├── api/
│   ├── serializers.py # DRF Serializers
│   └── views.py       # API endpoints
└── tests/             # Unit tests
trading_accounts/      # ✨ NEW - Account management
├── models.py          # TradingPlatform, TradingAccount
├── views.py           # CRUD CBVs
├── admin.py           # Admin interface
├── urls.py
└── templates/


integrations/
├── brokers/           # API clients (Binance, Kraken, etc.)
│   └── *_client.py
├── llm/               # LLM clients (OpenAI, Claude, etc.)
│   └── *_client.py
└── cache/             # Redis, caching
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
| `.instructions.md` | Main - Claude/Copilot instructions |
| `copilot-instructions.md` | GitHub Copilot root |
| `.github/copilot-instructions.md` | Official GitHub Copilot |
| `.prompt.md` | Prompt templates |
| `.agent.md` | Specialized agent modes |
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
# integrations/brokers/binance_client.py
from rate_limit import RateLimiter
from retry import retry

class BinanceClient:
    def __init__(self, api_key: str, api_secret: str):
        self.rate_limiter = RateLimiter(1200, period=60)
    
    @retry(max_attempts=3, backoff=2)
    def get_portfolio(self) -> dict:
        """Fetches portfolio."""
        self.rate_limiter.wait()
        # API call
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

## 📊 Phase 1 - Checklist

- [x] Authentication
- [ ] Data models
- [ ] Frontend visualization
- [ ] REST API
- [ ] Binance integration
- [ ] Basic analyses
- [ ] Tests 90%+

## 🔗 Resources

- Django: https://docs.djangoproject.com/
- DRF: https://www.django-rest-framework.org/
- Pytest: https://docs.pytest.org/
- Black: https://black.readthedocs.io/

---

**TIP**: Check `.prompt.md` for ready-to-adapt prompt templates!

**Version**: 1.0 | **Date**: 2026-07-08
