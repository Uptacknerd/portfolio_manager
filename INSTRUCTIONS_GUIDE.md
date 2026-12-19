# 📚 Guide des Fichiers d'Instructions Copilot/Claude

Votre projet est maintenant configuré avec des instructions optimisées pour Copilot et Claude. Voici comment les utiliser.

## 📁 Fichiers créés

### 1. **`.instructions.md`** (Principal)
- **Usage**: Charger automatiquement par Claude/Copilot dans le workspace
- **Contenu**: Documentation complète du projet
  - Architecture et stack technique
  - Conventions de code (PEP 8 strict)
  - Organisation des fichiers
  - Patterns recommandés
  - Notes de sécurité et performance
- **Quand utilisé**: À chaque conversation dans ce workspace

### 2. **`copilot-instructions.md`** (Root du projet)
- **Usage**: Détecté automatiquement par GitHub Copilot
- **Contenu**: Instructions concises pour GitHub Copilot
  - Vue d'ensemble du projet
  - Standards de code
  - Pièges à éviter
  - Quick reference
- **Quand utilisé**: Lorsque vous utilisez Copilot dans VS Code

### 3. **`.github/copilot-instructions.md`** (Alternative)
- **Usage**: Format GitHub Copilot officiel
- **Contenu**: Version française complète du projet
- **Quand utilisé**: Référence sur GitHub, projets collaboratifs

### 4. **`.prompt.md`** (Templates)
- **Usage**: Exemples de prompts pour tâches spécifiques
- **Contenu**: 
  - 8 catégories de prompts
  - Templates prêts à copier/adapter
  - Tips pour prompts efficaces
  - Exemples de bons prompts
- **Quand utilisé**: Avant de poser une question complexe à Copilot/Claude

### 5. **`.agent.md`** (Modes spécialisés)
- **Usage**: Définit des modes d'agent pour différents contextes
- **Contenu**:
  - Mode `code-strict`: Code + tests stricts
  - Mode `architecture`: Design et planning
  - Mode `debug`: Déboguer et optimiser
  - Mode `integration`: Intégrer APIs
  - Mode `test-driven`: TDD avec 90%+ couverture
  - Mode `docs`: Documentation complète
  - Mode `security`: Audit sécurité
- **Quand utilisé**: Ajouter le mode au début de votre prompt

---

## 🚀 Comment utiliser efficacement

### Scénario 1: Créer une nouvelle feature

```markdown
# Mode: architecture + test-driven

Je dois créer un service pour analyser les positions du portfolio.

Objectif:
- Calculer ROI, Sharpe ratio, drawdown max
- Filtrer par période (daily/weekly/monthly/yearly)
- Retourner dict avec toutes les métriques

Demandes:
1. Architecture proposée (quelle structure)
2. Code complet du service
3. Tests avec 90%+ couverture
```

→ Copilot/Claude répondra en respectant les modes et conventions du projet

### Scénario 2: Intégrer une nouvelle API (ex: Binance)

```markdown
# Mode: integration + code-strict

Je dois intégrer l'API Binance pour lire le portfolio utilisateur.

API: https://binance-docs.com/...
Rate limit: 1200 req/min
Auth: API Key + Secret

Demandes:
- Client class (integrations/brokers/binance_client.py)
- Rate limiting + retry logic
- Gestion sécurisée secrets (.env)
- Tests mocks complets
```

→ Code production-ready avec tous les pièges couverts

### Scénario 3: Déboguer une performance

```markdown
# Mode: debug + performance

J'ai un problème de performance dans la vue des positions.

Stack trace:
[COLLER LE TRACE]

Contexte:
- Fichier: positions/views.py::portfolio_list
- Temps actuel: 5 secondes (trop lent)
- Expected: < 500ms

Demandes:
- Root cause analysis
- Code optimisé
- Vérifier N+1 queries
- Tests avant/après
```

→ Analyse approfondie avec solutions et prévention

### Scénario 4: Écrire des tests pour une fonction existante

```markdown
# Mode: test-driven

Je dois tester la fonction `calculate_metrics` (positions/services/portfolio_analyzer.py).

Cette fonction:
- Prend portfolio_id (int) et period (str)
- Retourne dict avec ROI, Sharpe, drawdown
- Lève PortfolioNotFound si portfolio n'existe pas
- Lève InvalidPeriod si période invalide

Demandes:
- Tests pytest complets
- Coverage 90%+
- Tests happy path + edge cases + erreurs
- Fixtures reusables
```

→ Suite de tests prête à utiliser

---

## 💡 Tips pour de meilleurs résultats

### ✅ À FAIRE
1. **Commencer par le mode pertinent** (`# Mode: code-strict`, etc.)
2. **Donner contexte complet** (What, Why, Where, When)
3. **Inclure les contraintes** (PEP 8, 90% tests, etc.)
4. **Paster code/traces pertinentes** au lieu de décrire
5. **Être spécifique** plutôt que vague
6. **Vérifier et adapter** la réponse si nécessaire

### ❌ À ÉVITER
1. ❌ Prompt trop vague: "aide-moi à coder" sans contexte
2. ❌ Oublier les contraintes du projet
3. ❌ Mélanger plusieurs demandes dans un prompt
4. ❌ Coller des secrets (API keys, passwords)
5. ❌ Ignorer la réponse sans adapter si différente
6. ❌ Supposer sans demander contexte manquant

---

## 📖 Conventions rappel rapide

### Python
```python
# ✅ Correct
def calculate_portfolio_roi(portfolio_id: int, period: str = 'monthly') -> dict:
    """Calcule le ROI du portfolio.
    
    Args:
        portfolio_id: ID unique du portfolio
        period: Période d'analyse (daily/weekly/monthly/yearly)
    
    Returns:
        Dict avec ROI en pourcentage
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
    """Test calcul metrics pour portfolio valide."""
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
        """Récupère portfolio utilisateur."""
        pass

# ❌ Incorrect
class Binance:
    def getPortfolio(self):
        pass
```

---

## 🎯 Priorités Phase 1 (Rappel)

- [x] ✅ Authentification basique (DONE)
- [ ] 🔄 Modèles de données (Position, Portfolio, Asset)
- [ ] 🔄 Visualisation frontend des positions
- [ ] 🔄 API REST endpoints
- [ ] 🔄 Intégration Binance
- [ ] 🔄 Analyses ROI/allocations
- [ ] 🔄 Tests 90%+ couverture

---

## 🆘 Besoin d'aide?

### Si vous avez une question...
1. Consultez `.prompt.md` pour un template pertinent
2. Choisissez le mode approprié (`.agent.md`)
3. Copiez/adaptez le template à votre besoin
4. Posez la question à Copilot/Claude

### Si quelque chose ne semble pas PEP 8...
1. Vérifiez contre les conventions dans `.instructions.md`
2. Utilisez `# Mode: code-strict` pour forcer les standards
3. N'hésitez pas à demander refactoring/correction

### Si vous trouvez une limite...
- Détaillez le contexte complet
- Mentionnez les contraintes (performances, coûts LLM, etc.)
- Demandez les options/trade-offs

---

## 🔄 Mise à jour des instructions

Si le projet évolue significativement:
1. Mettez à jour `.instructions.md` (le fichier principal)
2. Synchronisez les changements dans `copilot-instructions.md`
3. Ajoutez de nouveaux templates dans `.prompt.md` si nécessaire
4. Mettez à jour `.agent.md` avec nouveaux modes si pertinent

---

## 📋 Checklist intégration

Après une première utilisation:

- [ ] Vous avez lu `.instructions.md` complètement
- [ ] Vous comprenez les conventions PEP 8 du projet
- [ ] Vous connaissez les patterns (Service Layer, etc.)
- [ ] Vous avez un template de prompt adapté à votre besoin
- [ ] Vous utilisez un mode d'agent pertinent
- [ ] Vous testez toutes les features à 90%+

---

## 🌟 Bonnes pratiques

1. **Toujours utiliser un mode** (`# Mode: ...`)
2. **Inclure le contexte complet** dans le prompt
3. **Vérifier et adapter** la réponse (c'est une base, pas final)
4. **Respecter les conventions** du projet
5. **Tester 90%+** avant de merger
6. **Documenter** les décisions architecturales

---

**Vous êtes maintenant prêt! 🚀 Commencez par consulter `.prompt.md` pour un prompt d'exemple, puis utilisez le mode approprié pour votre tâche.**

---

**Créé**: 2026-07-08 | **Version**: 1.0
