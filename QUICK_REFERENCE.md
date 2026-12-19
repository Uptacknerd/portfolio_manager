# Quick Reference - Portfolio Manager

## 🚀 Démarrage rapide

```bash
# Activer l'environnement
source venv/bin/activate

# Lancer le serveur
python manage.py runserver

# URL de login
http://localhost:8000/login/
Credentials: admin / admin

# Nouvelles URLs ✨
http://localhost:8000/dashboard/           # Tableau de bord
http://localhost:8000/trading-accounts/    # Gestion des comptes
```

## 📋 Conventions clés

| Aspect | Règle |
|--------|-------|
| **Type Hints** | Obligatoires pour fonctions publiques |
| **Line Length** | Max 100 chars (Black formatter) |
| **Docstrings** | Google-style obligatoires |
| **Naming** | `snake_case` (foncs), `PascalCase` (classes) |
| **Tests** | 90%+ couverture MINIMUM |
| **Imports** | stdlib → 3rd-party → local (isort) |
| **CRUD** | Utiliser CBV (ListView, CreateView, UpdateView, DeleteView) |

## 🗂️ Structure clé

```
positions/
├── models.py          # Modèles ORM
├── views.py           # Vues Django
├── services/          # Logique métier (Service Layer)
├── api/
│   ├── serializers.py # DRF Serializers
│   └── views.py       # API endpoints
└── tests/             # Tests unitaires
trading_accounts/      # ✨ NOUVEAU - Gestion des comptes
├── models.py          # TradingPlatform, TradingAccount
├── views.py           # CRUD CBV
├── admin.py           # Admin interface
├── urls.py
└── templates/


integrations/
├── brokers/           # Clients API (Binance, Kraken, etc.)
│   └── *_client.py
├── llm/               # Clients LLM (OpenAI, Claude, etc.)
│   └── *_client.py
└── cache/             # Redis, caching
```

## ⚙️ Commandes essentielles

> 💡 Au premier lancement, le tunnel de configuration `/setup/` remplace les
> commandes d'installation (migrations, compte admin, plateformes).

```bash
# Database
python manage.py makemigrations
python manage.py migrate

# Admin (optionnel — le tunnel /setup/ le fait à votre place)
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

## 🔐 Sécurité

| ❌ Interdit | ✅ À Faire |
|-----------|-----------|
| API keys en code | Utiliser `.env` |
| Passwords en git | .gitignore + env vars |
| Raw SQL queries | Django ORM exclusivement |
| Pas de validation | Django validators + ORM |
| Appels API réels en tests | Mocks avec `responses` |

## 🚫 Erreurs courantes

| Problème | Solution |
|----------|----------|
| N+1 queries | `select_related()` / `prefetch_related()` |
| Rate limit API | Implémenter `RateLimiter` |
| API calls échouent sans retry | Ajouter `@retry` avec backoff |
| Tests incomplets | Viser 90%+ couverture |
| Secrets en Git | Utiliser .env + .gitignore |

## 📚 Fichiers d'instructions

| Fichier | Usage |
|---------|-------|
| `.instructions.md` | Principal - Instructions Claude/Copilot |
| `copilot-instructions.md` | GitHub Copilot root |
| `.github/copilot-instructions.md` | GitHub Copilot officiel |
| `.prompt.md` | Templates de prompts |
| `.agent.md` | Modes d'agent spécialisés |
| `INSTRUCTIONS_GUIDE.md` | Guide comment utiliser |

## 💡 Pattern service exemple

```python
# positions/services/portfolio_analyzer.py
class PortfolioAnalyzerService:
    """Analyse centralisée des portfolios."""
    
    def __init__(self, db_session=None, cache=None):
        self.db = db_session
        self.cache = cache
    
    def calculate_metrics(self, portfolio_id: int) -> dict:
        """Calcule ROI, Sharpe, drawdown."""
        # Logique métier ici
        return {
            'roi': 0.15,
            'sharpe_ratio': 1.2,
            'max_drawdown': -0.08
        }
```

## 🧪 Pattern test exemple

```python
# positions/tests/test_portfolio_analyzer.py
import pytest
from positions.services import PortfolioAnalyzerService

class TestPortfolioAnalyzer:
    @pytest.fixture
    def analyzer(self):
        return PortfolioAnalyzerService()
    
    def test_calculate_metrics(self, analyzer):
        """Test calcul metrics."""
        result = analyzer.calculate_metrics(portfolio_id=1)
        assert 'roi' in result
        assert -1.0 <= result['roi'] <= 10.0
```

## 🔌 Pattern client API

```python
# integrations/brokers/binance_client.py
from rate_limit import RateLimiter
from retry import retry

class BinanceClient:
    def __init__(self, api_key: str, api_secret: str):
        self.rate_limiter = RateLimiter(1200, period=60)
    
    @retry(max_attempts=3, backoff=2)
    def get_portfolio(self) -> dict:
        """Récupère portfolio."""
        self.rate_limiter.wait()
        # Appel API
```

## 🎯 Prompts utiles

### Créer une feature
```markdown
# Mode: code-strict + test-driven

Je dois [DESCRIPTION].

Demandes:
1. Code complet avec type hints
2. Tests avec 90%+ couverture
3. Docstrings Google-style
```

### Intégrer une API
```markdown
# Mode: integration

Je dois intégrer [API_NAME].

API: [URL]
Rate limit: [LIMITS]
Auth: [TYPE]

Demandes:
- Client class
- Rate limiting + retry
- Tests mocks
- Secrets en .env
```

### Déboguer
```markdown
# Mode: debug

Erreur: [ERROR]
Stack trace: [TRACE]
Contexte: [CONTEXT]

Demandes:
- Root cause
- Fix proposée
- Prévention
```

## 📊 Phase 1 - Checklist

- [x] Authentification
- [ ] Modèles de données
- [ ] Visualisation frontend
- [ ] API REST
- [ ] Intégration Binance
- [ ] Analyses de base
- [ ] Tests 90%+

## 🔗 Resources

- Django: https://docs.djangoproject.com/
- DRF: https://www.django-rest-framework.org/
- Pytest: https://docs.pytest.org/
- Black: https://black.readthedocs.io/

---

**TIP**: Consultez `.prompt.md` pour des templates de prompts prêts à adapter!

**Version**: 1.0 | **Date**: 2026-07-08
