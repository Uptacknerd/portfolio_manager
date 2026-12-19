# 📚 Guide to Copilot/Claude Instruction Files

This project is configured with instructions for GitHub Copilot and Claude
Code. Here is what exists and how to use it.

## 📁 Files in place

### 1. **`copilot-instructions.md`** (project root)
- **Usage**: automatically detected by GitHub Copilot
- **Content**: project overview, code standards, domain patterns,
  pitfalls to avoid, quick reference
- **When used**: in every Copilot conversation in this workspace

### 2. **`.claude/agents/*.md`** (specialized agents)
- **Usage**: agent definitions for Claude Code / Copilot agent mode
- **Content**: one agent per responsibility:
  - `coordinator` — entry point for multi-step work; classifies and delegates
  - `researcher` — discovers broker/LLM API contracts, documents them in `docs/`
  - `coder` — implements behavior changes with TDD
  - `tester` — writes or fixes unit tests only
  - `code-organization` — structural refactors and module boundaries
  - `reviewer` — reviews diffs for correctness, conventions, safety
  - `security` — security review of auth, encryption, secrets handling
- **When used**: delegate multi-step or cross-app work to the coordinator

### 3. **`TRADING_ACCOUNTS_DOC.md`**
- **Usage**: detailed feature documentation for the trading accounts app
- **When used**: before working on accounts, sync, or broker integrations

### 4. **`docs/`**
- **Usage**: technical manual (data models) and user manual
- **When used**: architecture reference

## 🚀 How to use it effectively

### Scenario 1: Create a new feature

Delegate to the `coordinator` agent, or work through the pipeline:
`researcher` (verify the contract) → `tester` (red test) → `coder`
(green implementation) → `reviewer` (verify).

### Scenario 2: Integrate a new broker API

1. Ask the `researcher` agent to discover and document the API
   request/response contracts in `docs/` and `TRADING_ACCOUNTS_DOC.md`
2. Only implement once the contract is verified (TDD: failing test first)
3. Never contact real brokers in tests — mocks or fakes only

### Scenario 3: Debug an issue

Provide the full context: error message, stack trace, file, expected
behavior. Ask for root cause, proposed fix, and prevention.

### Scenario 4: Write tests for existing code

Ask the `tester` agent. The suite uses the Django test runner
(`uv run python manage.py test`); tests live in each app's `tests.py`.

## 💡 Tips for better results

### ✅ DO
1. **Provide full context** (What, Why, Where, When)
2. **Include the constraints** (PEP 8, tests, app boundaries)
3. **Paste relevant code/traces** instead of describing them
4. **Be specific** rather than vague
5. **Verify and adapt** the response if necessary

### ❌ AVOID
1. ❌ Too vague a prompt: "help me code" without context
2. ❌ Forgetting the project's constraints (see `copilot-instructions.md`)
3. ❌ Mixing several requests in one prompt
4. ❌ Pasting secrets (API keys, passwords)
5. ❌ Ignoring the response without adapting it if it differs
6. ❌ Assuming instead of asking for missing context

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
def test_calculate_metrics_valid_portfolio(self):
    """Test metrics calculation for a valid portfolio."""
    result = calculate_metrics(portfolio_id=1)
    self.assertIn('roi', result)

# ❌ Incorrect
def test1():
    pass
```

### App boundaries
- `accounts` owns authentication and the setup wizard
- `trading_accounts` owns broker accounts, credentials, positions,
  transactions and synchronization
- `portfolio` owns project settings and wiring
- Broker calls go through the service layer
  (`trading_accounts/broker_service.py`), never directly from views

## 🔄 Updating the instructions

If the project evolves significantly:
1. Update `copilot-instructions.md` (the main file)
2. Update the relevant agent in `.claude/agents/` if its role changes
3. Keep `TRADING_ACCOUNTS_DOC.md` and `docs/` in sync with behavior changes

## 🌟 Best practices

1. **Include full context** in every prompt
2. **Verify and adapt** the response (it's a starting point, not final)
3. **Respect the project's conventions**
4. **Test before merging** (`uv run python manage.py test`)
5. **Document** architectural decisions

---

**Created**: 2026-07-08 | **Updated**: 2026-12-19 | **Version**: 2.0
