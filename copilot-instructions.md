<!-- GitHub Copilot Instructions for Portfolio Manager -->

# Portfolio Manager - Copilot Instructions

Portfolio Manager is an investment portfolio management application that integrates with multiple trading platforms (Degiro, Bourse Direct, eToro) via local connector packages, with LLM-powered analysis planned.

## Core Domain Knowledge

### Application Purpose
- **What**: Investment portfolio management application (stocks, crypto, forex)
- **Key Features**: Position tracking, asset analysis, order suggestions, LLM-powered insights
- **Users**: Individual investors, traders, portfolio managers

### Tech Stack Context
- **Backend**: Django 5.2 (monolithic, no DRF yet)
- **Database**: SQLite (`db.sqlite3`)
- **Frontend**: Django templates
- **Broker integrations**: local packages under `packages/connectors/`
  (degiro_api, boursedirect_api, etoro_api) and `packages/collectors/`
  (investing_api)
- **Python Version**: 3.11+

### Project Phase
**Phase 1 Priority**: Frontend visualization of positions and analytics

## Code Quality Expectations

### Python Standards (STRICT PEP 8)
- Line length: max 100 characters (Black formatter)
- Type hints: REQUIRED for all public functions
- Docstrings: Google-style for all functions/classes
- Import order: stdlib → third-party → local (isort)
- Naming: `snake_case` for functions/vars, `PascalCase` for classes, `UPPER_SNAKE_CASE` for constants

### Test Coverage Requirement
**Minimum 90%** coverage for critical paths
- Unit tests for business logic, models, utilities
- Integration tests with mocked external APIs
- Test file location: `module_name/tests/test_*.py`
- Framework: pytest recommended

### Code Organization
```
Module Pattern:
- models.py: ORM models
- views.py: Business logic & Django views
- serializers.py: DRF serializers (if API)
- services/: Core business services (PortfolioAnalyzer, PositionCalculator, etc)
- tests/: Comprehensive test suite
- migrations/: Django migrations
```

## Domain-Specific Patterns

### Service Layer (Recommended)
Use service classes to encapsulate business logic, separate from views/serializers:

```python
class PortfolioAnalyzerService:
    """Centralized portfolio analysis."""
    def calculate_metrics(self, portfolio_id: int) -> dict:
        """Returns ROI, Sharpe ratio, max drawdown, etc."""
        pass
```

### API Client Pattern
All external broker/exchange integrations should:
- Implement rate limiting
- Include retry logic (exponential backoff)
- Use connection pooling
- Mock-friendly for testing

```python
class BrokerClient:
    def __init__(self, credentials: BrokerCredentials):
        self.rate_limiter = RateLimiter(1200, period=60)

    @retry(max_attempts=3, backoff=2)
    async def get_positions(self) -> list[Position]:
        pass
```

## Database Notes

### SQLite (current)
- All transactional data: users, accounts, positions, transactions,
  cash movements, sync jobs
- Use Django ORM exclusively (no raw SQL except for complex queries)
- Always add indexes for frequently queried fields

### Query Optimization
- Use `select_related()` and `prefetch_related()` to avoid N+1
- Add database indexes for sort/filter fields
- Use pagination for large result sets

## External Integrations

### Supported Brokers/Exchanges
- **Degiro**: async connector in `packages/connectors/degiro_api/`
  (see its API.md for endpoints and cash movement classification)
- **Bourse Direct**: async connector in `packages/connectors/boursedirect_api/`
- **eToro**: async connector in `packages/connectors/etoro_api/`
  (API key + user key authentication)
- All connectors implement the `BrokerConnector` contract from
  `packages/connectors/connector/`

### LLM Integrations Available
- **OpenAI**: GPT-4, GPT-3.5 (cost monitoring required)
- **Anthropic Claude**: Good for complex analysis
- **Ollama**: Local alternative (lower cost, privacy)
- **Google Gemini**: Supplementary option

**Important**: Mock all external API calls in tests; use responses library or unittest.mock

## Common Mistakes to Avoid

1. ❌ Hardcoding API keys → Use environment variables
2. ❌ Ignoring rate limits → Implement rate limiter
3. ❌ No retry logic → Add exponential backoff for network calls
4. ❌ Missing type hints → Add to public functions
5. ❌ Low test coverage → Aim for 90%+
6. ❌ Blocking operations in views → Use Celery for async tasks
7. ❌ No pagination → Limit querysets with pagination
8. ❌ Timezone confusion → Always store UTC in DB
9. ❌ Raw SQL queries → Use ORM exclusively
10. ❌ Forgotten .env secrets → Use environment variables and .gitignore

## When Working on Features

### Feature Checklist
- [ ] Understand the domain (what is this portfolio feature for?)
- [ ] Check existing models/services (reuse, don't duplicate)
- [ ] Write tests first or alongside code (90%+ coverage)
- [ ] Add type hints to all public functions
- [ ] Follow PEP 8 (Black + Pylint)
- [ ] Document complex logic with docstrings
- [ ] Consider performance (N+1 queries, rate limits)
- [ ] Add to API endpoints if needed
- [ ] Update frontend if user-facing

### For API Integration Work
- [ ] Check rate limits and implement rate limiter
- [ ] Add retry logic with exponential backoff
- [ ] Mock responses in tests (use `responses` library)
- [ ] Handle authentication securely (env vars)
- [ ] Add proper error handling and logging
- [ ] Document API-specific behavior (pagination, timeouts)

### For Frontend Work
- [ ] Use Django template context variables (no magic strings)
- [ ] Add CSRF tokens to forms
- [ ] Make responsive (mobile-first approach)
- [ ] Use Charts.js or Plotly for financial visualizations
- [ ] Test across browsers

## Environmental Requirements

**Environment variables (no .env file required; see README):**
```
BROKER_ENCRYPTION_KEY   # Fernet master key (or use the key file)
DJANGO_SECRET_KEY       # Optional: independent Django signing key
DJANGO_DEBUG            # "1" by default; set "0" in production
DJANGO_ALLOWED_HOSTS    # Comma-separated hosts ("*" by default)
PORTFOLIO_KEY_FILE      # Custom path for the encryption key file
```
Broker credentials are stored encrypted in the database, not in env vars.

## Quick Reference

**Running the app:**
```bash
./run.sh   # or: uv run python manage.py runserver
# Visit http://localhost:8000/ — the /setup/ wizard runs on first launch
```

**Testing:**
```bash
uv run python manage.py test
```

**Database:**
```bash
python manage.py makemigrations
python manage.py migrate
```

**Code Quality:**
```bash
black . --line-length 100
pylint **/*.py
isort .
```

---

**Last updated**: 2026-12-19

## Git Conventions

- **Commit messages must be written in English** (subject line + body),
  even though the user communicates in French.
- Use the imperative mood for the subject (e.g. "Consolidate broker
  account management into a single page").
- Keep the subject under 72 characters; add a blank line before the body.
- The body lists the main changes as bullet points when the change is
  non-trivial.
