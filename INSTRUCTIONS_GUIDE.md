# 📚 Guide to Copilot/Claude Instruction Files

Your project is now configured with instructions optimized for Copilot and Claude. Here is how to use them.

## 📁 Files created

### 1. **`.instructions.md`** (Main)
- **Usage**: Automatically loaded by Claude/Copilot in the workspace
- **Content**: Complete project documentation
  - Architecture and tech stack
  - Code conventions (strict PEP 8)
  - File organization
  - Recommended patterns
  - Security and performance notes
- **When used**: In every conversation in this workspace

### 2. **`copilot-instructions.md`** (Project root)
- **Usage**: Automatically detected by GitHub Copilot
- **Content**: Concise instructions for GitHub Copilot
  - Project overview
  - Code standards
  - Pitfalls to avoid
  - Quick reference
- **When used**: When you use Copilot in VS Code

### 3. **`.github/copilot-instructions.md`** (Alternative)
- **Usage**: Official GitHub Copilot format
- **Content**: Complete French version of the project
- **When used**: Reference on GitHub, collaborative projects

### 4. **`.prompt.md`** (Templates)
- **Usage**: Example prompts for specific tasks
- **Content**: 
  - 8 prompt categories
  - Ready-to-copy/adapt templates
  - Tips for effective prompts
  - Examples of good prompts
- **When used**: Before asking Copilot/Claude a complex question

### 5. **`.agent.md`** (Specialized modes)
- **Usage**: Defines agent modes for different contexts
- **Content**:
  - `code-strict` mode: Code + strict tests
  - `architecture` mode: Design and planning
  - `debug` mode: Debugging and optimization
  - `integration` mode: Integrating APIs
  - `test-driven` mode: TDD with 90%+ coverage
  - `docs` mode: Complete documentation
  - `security` mode: Security audit
- **When used**: Add the mode at the beginning of your prompt

---

## 🚀 How to use it effectively

### Scenario 1: Create a new feature

```markdown
# Mode: architecture + test-driven

I need to create a service to analyze portfolio positions.

Goal:
- Calculate ROI, Sharpe ratio, max drawdown
- Filter by period (daily/weekly/monthly/yearly)
- Return dict with all metrics

Requests:
1. Proposed architecture (which structure)
2. Complete service code
3. Tests with 90%+ coverage
```

→ Copilot/Claude will respond while respecting the project's modes and conventions

### Scenario 2: Integrate a new API (e.g. Binance)

```markdown
# Mode: integration + code-strict

I need to integrate the Binance API to read the user's portfolio.

API: https://binance-docs.com/...
Rate limit: 1200 req/min
Auth: API Key + Secret

Requests:
- Client class (integrations/brokers/binance_client.py)
- Rate limiting + retry logic
- Secure secrets management (.env)
- Complete mock tests
```

→ Production-ready code with all the pitfalls covered

### Scenario 3: Debug a performance issue

```markdown
# Mode: debug + performance

I have a performance problem in the positions view.

Stack trace:
[PASTE THE TRACE]

Context:
- File: positions/views.py::portfolio_list
- Current time: 5 seconds (too slow)
- Expected: < 500ms

Requests:
- Root cause analysis
- Optimized code
- Check for N+1 queries
- Before/after tests
```

→ In-depth analysis with solutions and prevention

### Scenario 4: Write tests for an existing function

```markdown
# Mode: test-driven

I need to test the `calculate_metrics` function (positions/services/portfolio_analyzer.py).

This function:
- Takes portfolio_id (int) and period (str)
- Returns dict with ROI, Sharpe, drawdown
- Raises PortfolioNotFound if the portfolio doesn't exist
- Raises InvalidPeriod if the period is invalid

Requests:
- Complete pytest tests
- Coverage 90%+
- Happy path + edge cases + error tests
- Reusable fixtures
```

→ Ready-to-use test suite

---

## 💡 Tips for better results

### ✅ DO
1. **Start with the relevant mode** (`# Mode: code-strict`, etc.)
2. **Provide full context** (What, Why, Where, When)
3. **Include the constraints** (PEP 8, 90% tests, etc.)
4. **Paste relevant code/traces** instead of describing them
5. **Be specific** rather than vague
6. **Verify and adapt** the response if necessary

### ❌ AVOID
1. ❌ Too vague a prompt: "help me code" without context
2. ❌ Forgetting the project's constraints
3. ❌ Mixing several requests in one prompt
4. ❌ Pasting secrets (API keys, passwords)
5. ❌ Ignoring the response without adapting it if it differs
6. ❌ Assuming instead of asking for missing context

---

## 📖 Quick reminder of conventions

### Python
```python
# ✅ Correct
def calculate_portfolio_roi(portfolio_id: int, period: str = 'monthly') -> dict:
    """Calculates the portfolio ROI.
    
    Args:
        portfolio_id: Unique portfolio ID
        period: Analysis period (daily/weekly/monthly/yearly)
    
    Returns:
        Dict with ROI as a percentage
    """
    pass

# ❌ Incorrect
def calcPortfolioROI(portfolio_id, period='monthly'):
    """Calculate ROI"""
    pass
```

### Tests
```python
# ✅ Correct
def test_calculate_metrics_valid_portfolio():
    """Test metrics calculation for a valid portfolio."""
    analyzer = PortfolioAnalyzerService()
    result = analyzer.calculate_metrics(portfolio_id=1)
    assert 'roi' in result

# ❌ Incorrect
def test1():
    pass
```

### API Clients
```python
# ✅ Correct
class BinanceClient:
    def __init__(self, api_key: str, api_secret: str):
        self.rate_limiter = RateLimiter(1200, period=60)
    
    @retry(max_attempts=3)
    def get_portfolio(self) -> dict:
        """Retrieves the user's portfolio."""
        pass

# ❌ Incorrect
class Binance:
    def getPortfolio(self):
        pass
```

---

## 🎯 Phase 1 priorities (Reminder)

- [x] ✅ Basic authentication (DONE)
- [ ] 🔄 Data models (Position, Portfolio, Asset)
- [ ] 🔄 Frontend visualization of positions
- [ ] 🔄 REST API endpoints
- [ ] 🔄 Binance integration
- [ ] 🔄 ROI/allocation analyses
- [ ] 🔄 Tests with 90%+ coverage

---

## 🆘 Need help?

### If you have a question...
1. Check `.prompt.md` for a relevant template
2. Choose the appropriate mode (`.agent.md`)
3. Copy/adapt the template to your needs
4. Ask the question to Copilot/Claude

### If something doesn't look PEP 8-compliant...
1. Check against the conventions in `.instructions.md`
2. Use `# Mode: code-strict` to enforce the standards
3. Feel free to ask for refactoring/correction

### If you hit a limitation...
- Detail the full context
- Mention the constraints (performance, LLM costs, etc.)
- Ask for options/trade-offs

---

## 🔄 Updating the instructions

If the project evolves significantly:
1. Update `.instructions.md` (the main file)
2. Synchronize the changes in `copilot-instructions.md`
3. Add new templates in `.prompt.md` if necessary
4. Update `.agent.md` with new modes if relevant

---

## 📋 Integration checklist

After a first use:

- [ ] You have read `.instructions.md` completely
- [ ] You understand the project's PEP 8 conventions
- [ ] You know the patterns (Service Layer, etc.)
- [ ] You have a prompt template suited to your needs
- [ ] You use a relevant agent mode
- [ ] You test all features at 90%+

---

## 🌟 Best practices

1. **Always use a mode** (`# Mode: ...`)
2. **Include full context** in the prompt
3. **Verify and adapt** the response (it's a starting point, not final)
4. **Respect the project's conventions**
5. **Test at 90%+** before merging
6. **Document** architectural decisions

---

**You're now ready! 🚀 Start by checking `.prompt.md` for an example prompt, then use the appropriate mode for your task.**

---

**Created**: 2026-07-08 | **Version**: 1.0
