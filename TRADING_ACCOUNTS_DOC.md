# Gestion des Comptes de Trading

## 📋 Vue d'ensemble

L'application de gestion des comptes de trading permet aux utilisateurs de configurer leurs comptes chez différents courtiers (Degiro, eToro, Bourse Direct, etc.), de synchroniser leurs positions, transactions et mouvements de caisse, et de consulter leurs données localement.

**URL**: `/trading-accounts/`

## 🎯 Fonctionnalités

### 1. **Visualiser les comptes** (READ)
- Liste de tous les comptes de l'utilisateur
- Affiche: Nom, Plateforme, Statut (Actif/Inactif), Date de création
- Tableau responsive avec actions

**URL**: `/trading-accounts/`

### 2. **Créer un nouveau compte** (CREATE)
- Formulaire simple avec 3 champs:
  - **Nom du compte**: Texte libre (ex: "Mon Degiro", "Trading Pro")
  - **Plateforme**: Sélection parmi les plateformes disponibles
  - **Statut**: Case à cocher "Compte actif"
- Validation: Impossible d'avoir deux comptes avec le même nom sur la même plateforme

**URL**: `/trading-accounts/create/`

### 3. **Modifier un compte** (UPDATE)
- Permet de changer:
  - Nom du compte
  - Plateforme
  - Statut (Actif/Inactif)
- Validation complète

**URL**: `/trading-accounts/<id>/edit/`

### 4. **Supprimer un compte** (DELETE)
- Page de confirmation avec avertissement
- Affiche les détails du compte avant suppression
- Action irréversible

**URL**: `/trading-accounts/<id>/delete/`

### 5. **Identifiants broker et session**
- Identifiant, mot de passe et jeton de session chiffrés (Fernet) en base
- Page de credentials: `/trading-accounts/<id>/broker-credentials/`
- Page de login broker (2FA TOTP, SMS, in-app, captcha): `/trading-accounts/<id>/broker-login/`
- La session est réutilisée tant qu'elle est valide ; reconnexion automatique si rejetée

### 6. **Découverte des portefeuilles**
- Degiro: un compte broker peut contenir plusieurs portefeuilles ; la découverte
  (`/trading-accounts/<id>/discover-portfolios/`) les récupère et crée un
  `TradingPortfolio` par portefeuille broker.
- eToro: authentification par clés API (API key + user key).

### 7. **Synchronisation**
Trois types de tâches, exécutées en arrière-plan (worker in-process) avec une
page de progression dédiée :

| Tâche | URL | Effet |
|---|---|---|
| Positions | `/trading-accounts/<id>/broker-sync/` | Positions + soldes de cash + référentiel d'instruments, puis transactions incrémentales bornées à la date du snapshot |
| Transactions incrémentales | `/trading-accounts/<id>/transactions-sync/incremental/` | Transactions et mouvements de cash depuis le dernier mouvement connu (depuis l'époque si la base est vide) |
| Transactions complètes | `/trading-accounts/<id>/transactions-sync/full/` | Tout l'historique depuis 1970 |

**Page de progression** (`/sync-jobs/<id>/`): spinner, barre de progression et
checklist des étapes (Connexion → Positions → Téléchargement → Transactions →
Mouvements de cash → Instruments → Terminé). L'étape courante est pollée toutes
les 1,2 s via `/sync-jobs/<id>/status/` (JSON), de sorte que l'utilisateur voit
la synchro avancer même quand une étape est lente.

### 8. **Transactions et mouvements de caisse**
- **Transactions de trading** (`TradingTransaction`): achats, ventes, dividendes,
  cash-in/out, avec devise, frais et taux de change.
- **Mouvements de caisse** (`CashMovementRecord`): grand livre Degiro
  (`accountoverview`). Les mouvements ne portent pas de type numérique : leur
  catégorie (dividende, impôt sur dividende, cash-in, cash-out, frais, intérêts,
  change) est déduite du **libellé multilingue** par le connecteur
  (`degiro_api.cash_classification`). Les montants sont convertis dans la devise
  de base du compte via les taux FX Degiro. Les sweeps internes ne sont pas
  stockés. Upsert idempotent sur l'identifiant broker.
- **Référentiel d'instruments** (`BrokerInstrument`): table globale associant
  l'identifiant d'instrument du broker (cloisonné par plateforme) au nom,
  ticker, ISIN, devise, et place de marché (nom, code MIC, pays) résolue via le
  dictionnaire d'échanges Degiro. Alimenté par la synchro des positions **et**
  des transactions.
- Les pages de transactions affichent le **nom de l'instrument** (avec repli sur
  l'identifiant broker) et la place de marché.

## 🔧 Architecture Technique

### Modèles Django

#### `TradingAccount`
```python
class TradingAccount(models.Model):
    user = ForeignKey(User)                  # Propriétaire du compte
    name = CharField(max_length=100)         # Nom du compte
    platform = CharField(choices=...)        # Plateforme (setup_platforms)
    is_active = BooleanField(default=True)
    # Credentials et session chiffrés (Fernet)
    _broker_username, _broker_password, _session_token
    session_expires_at = DateTimeField(null=True)
    last_sync_at = DateTimeField(null=True)
    cash_balances = JSONField(default=dict)  # Soldes par devise
    portfolio_snapshot_at = DateTimeField(null=True)
```

#### `TradingPortfolio`
Portefeuille broker détenu dans un compte (Degiro : plusieurs par compte).
Unicité sur `(account, broker_portfolio_id)`.

#### `Position`
Position détenue, synchronisée depuis le broker. Upsert sur
`broker_position_id`.

#### `TradingTransaction`
Transaction de trading (BUY/SELL/DIVIDEND/CASHIN/CASHOUT/OTHER), upsert sur
`broker_transaction_id`.

#### `CashMovementRecord`
Mouvement de caisse normalisé (DIVIDEND, DIVIDEND_TAX, CASHIN, CASHOUT, FEE,
INTEREST, FX, UNKNOWN). Upsert sur `(portfolio, broker_movement_id)`.
Conserve le montant signé dans la devise d'origine **et** converti dans la
devise de base (`amount_in_base`, null si taux indisponible).

#### `BrokerInstrument`
Référence globale d'instrument, cloisonnée par broker :
unicité sur `(platform, broker_instrument_id)`. Champs : `name`, `ticker`,
`isin`, `currency`, `market_name`, `market_mic`, `market_country`.

#### `TradingAccountSyncJob`
Tâche de synchronisation en arrière-plan :
- `kind` : positions / transactions complètes / transactions incrémentales
- `status` : en attente, en cours, authentification requise, terminée, échec
- `stage` : étape courante affichée dans la checklist de progression
- `progress_percent`, `progress_message`, compteurs, défi d'authentification
  (état chiffré)

### Vues (Class-Based Views)

- **CRUD comptes** : `TradingAccountListView`, `CreateView`, `DeleteView`
- **Gestion broker** : `BrokerAccountManageView` (page unique : informations,
  identifiants, test de connexion, découverte des portefeuilles, synchro)
- **Synchro** : `BrokerTransactionSyncView`,
  `FullBrokerTransactionSyncView`, `SyncJobProgressView`, `SyncJobStatusView`
- **Consultation** : `AllPositionsView`, `AllTransactionsView`,
  `PortfolioTransactionsView`, `CurrencyChartsView`

Toutes les vues héritent de `LoginRequiredMixin` pour sécuriser l'accès.

### Worker de synchronisation

`sync_jobs.py` exécute les tâches dans un `ThreadPoolExecutor` (2 workers).
Chaque transition d'étape est persistée sur le job, ce qui alimente la page de
progression. La couche service (`broker_service.py`) signale la progression des
étapes de persistance via un callback (`download`, `transactions`,
`cash_movements`, `instruments`).

### Admin Django

Les comptes et plateformes sont gérés dans l'admin Django:

- **URL**: `/admin/trading_accounts/`
- Super-utilisateurs peuvent voir tous les comptes
- Utilisateurs normaux ne voient que leurs comptes
- Interface personnalisée avec filtres et recherche

## 🚀 Utilisation

### Pour synchroniser un compte Degiro

1. Renseignez les identifiants broker (page credentials)
2. Connectez-vous au broker (2FA si demandée)
3. Lancez la découverte des portefeuilles
4. Lancez **Positions** (remplit positions, cash et noms d'instruments détenus)
5. Lancez **Transactions complètes** si des identifiants d'instruments
   historiques manquent encore dans la table de référence

### Pour consulter les transactions

- Toutes les transactions : `/transactions/`
- Transactions d'un portefeuille : `/portfolios/<id>/transactions/`
- Le filtre accepte le nom de l'instrument ou son identifiant broker

## 🔐 Sécurité

- ✅ Authentification obligatoire (`LoginRequiredMixin`)
- ✅ Isolation par utilisateur (chaque utilisateur ne voit que ses comptes)
- ✅ Credentials broker chiffrés (Fernet, clé maîtresse : `BROKER_ENCRYPTION_KEY` ou fichier de clé créé au premier lancement — voir README « Clé maîtresse de chiffrement »)
- ✅ Enveloppe Fernet sur les données déposées dans le trousseau OS (keyring)
- ✅ `SECRET_KEY` Django dérivé du fichier de clé maîtresse (PBKDF2)
- ✅ État du défi d'authentification chiffré sur le job de synchro
- ✅ CSRF protection sur tous les formulaires (`{% csrf_token %}`)
- ✅ Validation des données côté serveur
- ✅ Suppression irréversible avec confirmation
- ✅ Admin panel filtré par utilisateur (non-superusers)

## 🧪 Tests

```bash
# Application Django (modèles, vues, services, worker)
uv run python manage.py test trading_accounts

# Connecteur Degiro (client API, classification des mouvements de caisse)
uv run --with pytest --with pytest-asyncio python -m pytest \
  packages/connectors/degiro_api/tests/ -q
```

## 🔗 URLs

| Route | Description |
|-------|-------------|
| `/trading-accounts/` | Liste des comptes |
| `/trading-accounts/create/` | Créer un compte |
| `/trading-accounts/<id>/edit/` | Modifier un compte |
| `/trading-accounts/<id>/delete/` | Supprimer un compte |
| `/trading-accounts/<id>/broker-credentials/` | Identifiants broker |
| `/trading-accounts/<id>/broker-login/` | Connexion broker (2FA/captcha) |
| `/trading-accounts/<id>/discover-portfolios/` | Découverte des portefeuilles |
| `/trading-accounts/<id>/broker-sync/` | Synchro des positions |
| `/trading-accounts/<id>/transactions-sync/incremental/` | Synchro incrémentale |
| `/trading-accounts/<id>/transactions-sync/full/` | Synchro complète |
| `/sync-jobs/<id>/` | Page de progression d'une synchro |
| `/sync-jobs/<id>/status/` | Statut JSON (polling) |
| `/positions/` | Liste des positions |
| `/transactions/` | Liste des transactions |
| `/portfolios/<id>/transactions/` | Transactions d'un portefeuille |
| `/charts/` | Graphiques d'évolution des devises |

## 📚 Documentation associée

- [README.md](README.md) — installation et démarrage
- [packages/connectors/degiro_api/README.md](packages/connectors/degiro_api/README.md) — connecteur Degiro
- [packages/connectors/degiro_api/API.md](packages/connectors/degiro_api/API.md) — référence des endpoints Degiro
  (dont la classification multilingue des mouvements de caisse et le
  dictionnaire d'échanges)

---

**Créé**: 2026-07-08 · **Mis à jour**: 2026-12-19
