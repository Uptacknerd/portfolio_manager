# Portfolio Manager - Django Application

Une application web Django avec authentification par login/password.

## 📋 Fonctionnalités

- ✅ Page de login avec authentification sécurisée
- ✅ Utilisateur admin pré-configuré (admin/admin)
- ✅ Admin panel Django intégré
- ✅ Déconnexion et gestion de session
- ✅ Interface moderne et responsive
- ✅ Protection des pages avec authentification
- ✅ **CRUD Comptes de Trading**: Gérer les comptes sur différentes plateformes (Degiro, eToro, Bourse Direct, etc.)
- ✅ **Synchronisation broker**: positions, transactions et mouvements de caisse (dividendes, impôts, cash-in/out) avec page de progression par étapes
- ✅ **Référentiel d'instruments**: noms et places de marché résolus depuis les identifiants broker
- ✅ Tableau de bord avec sections configurables

## 🚀 Installation

### 1. Créer un environnement virtuel

```bash
python3 -m venv venv
source venv/bin/activate  # Sur Linux/Mac
# ou
venv\Scripts\activate  # Sur Windows
```

### 2. Installer les dépendances

Les connecteurs broker vivent dans `packages/connectors/` de ce dépôt :

```bash
python -m pip install -e packages/connectors/connector -e packages/connectors/degiro_api -e packages/connectors/boursedirect_api -e packages/connectors/etoro_api
python -m pip install -e ".[test]"
```

Pour une installation sans les dépendances de test, utilisez `python -m pip install -e .`.

### 3. Lancer le serveur et configurer l'application

```bash
./run.sh          # Linux/Mac
run.bat           # Windows
```

Au premier lancement, un **tunnel de configuration** (`/setup/`) s'affiche
automatiquement. Il guide, sans aucune commande CLI :

1. **Initialisation de la base de données** (application des migrations) ;
2. **Création du compte administrateur** (identifiant, e-mail, mot de passe) ;
3. **État des plateformes de trading** détectées (Degiro, Bourse Direct,
   eToro) selon les connecteurs installés.

> Les commandes `python manage.py migrate`, `python setup_admin.py` et
> `python setup_platforms.py` restent disponibles pour les déploiements
> automatisés, mais ne sont plus nécessaires en usage normal.

### 4. Accéder à l'application

**Avec le script fourni:**
```bash
./run.sh          # Linux/Mac
run.bat           # Windows
```

**Ou manuellement:**
```bash
source .venv/bin/activate  # Activer le venv
python manage.py runserver
```

## 🌐 Accès à l'application

Une fois le serveur lancé, accédez à:

- **Page de login**: [http://localhost:8000/login/](http://localhost:8000/login/)
- **Admin panel**: [http://localhost:8000/admin/](http://localhost:8000/admin/)
- **Tableau de bord**: [http://localhost:8000/dashboard/](http://localhost:8000/dashboard/)
- **Gestion des comptes de trading**: [http://localhost:8000/trading-accounts/](http://localhost:8000/trading-accounts/)

### Clé maîtresse de chiffrement (fichier de clé)

Au premier lancement, l'application génère une clé maîtresse aléatoire de 32
octets (`secrets.token_bytes`) et l'écrit dans un fichier de clé dédié, **hors
du dépôt**, avec des permissions restrictives (0600) :

| OS | Emplacement par défaut |
|----|------------------------|
| Linux | `~/.local/share/portfolio-manager/secret.key` |
| macOS | `~/Library/Application Support/portfolio-manager/secret.key` |
| Windows | `%APPDATA%\portfolio-manager\secret.key` |

Cette clé maîtresse sert à :

1. **chiffrer en base** les identifiants broker, mots de passe et jetons de
   session (Fernet, via `trading_accounts/encryption.py`) ;
2. **chiffrer en enveloppe** tout ce qui est déposé dans le trousseau OS
   (OS Keyring) : un dump brut du trousseau ne révèle que du chiffré, inexploitable
   sans le fichier de clé ;
3. **dériver le `SECRET_KEY` Django** (signature des cookies de session, jetons
   CSRF, liens de réinitialisation de mot de passe) via PBKDF2 — la clé maîtresse
   brute n'est jamais exposée.

Ordre de résolution de la clé de chiffrement :

1. `BROKER_ENCRYPTION_KEY` (variable d'environnement, base64, 32 octets) —
   pour les déploiements gérés par un gestionnaire de secrets ;
2. le fichier de clé (créé au premier lancement s'il est absent).

Variables d'environnement associées :

- `PORTFOLIO_KEY_FILE` : chemin personnalisé du fichier de clé ;
- `DJANGO_SECRET_KEY` : force une clé de signature Django indépendante ;
- `DJANGO_DEBUG` : `1` par défaut (développement) ; mettre `0` en production ;
- `DJANGO_ALLOWED_HOSTS` : liste hôte(s) séparée(s) par des virgules
  (`*` par défaut, à restreindre en production, ex. `mon-domaine.fr,www.mon-domaine.fr`).

### Migration des données existantes

Après la mise en place de la clé maîtresse (ou après rotation de
`BROKER_ENCRYPTION_KEY`), rechiffrez les enregistrements existants :

```bash
python manage.py reencrypt_secrets
```

La commande décrypte chaque valeur avec la clé maîtresse active et la
rechiffre avec cette même clé. Les valeurs indécryptables (chiffrées avec une
ancienne clé perdue ou tournée) sont signalées et laissées intactes : il n'y a
**aucun fallback vers d'anciennes clés** — seule la clé maîtresse active
déchiffre les valeurs stockées.

### Clé de chiffrement des identifiants broker (déploiements gérés)

Pour les déploiements en production, définissez `BROKER_ENCRYPTION_KEY` avec une
clé Fernet aléatoire et stockez-la dans un gestionnaire de secrets (ou, au
minimum, dans l'environnement du service), séparément de la base de données.
Générez-la avec :

```bash
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Injectez la même clé dans chaque processus Django et chaque worker de
synchronisation. Conservez une sauvegarde protégée : changer ou perdre cette clé
rend les secrets déjà chiffrés illisibles. La migration `0007` rechiffre les
identifiants et secrets existants avec la clé active; définissez donc la clé avant
de l'exécuter et conservez-la.

### Limites du modèle de menace

Le fichier de clé sur disque protège contre le **vol hors ligne** (copie de
`db.sqlite3`, dump du trousseau OS) : sans le fichier de clé, les données sont
inexploitables. Il ne protège **pas** contre une application malveillante
exécutée sous le même compte utilisateur (qui pourrait lire le fichier de clé) ;
pour cette menace, préférez `BROKER_ENCRYPTION_KEY` injecté par un gestionnaire
de secrets externe au fichier de clé.

## 📁 Structure du projet

```
portfolio manager - monorepo/
├── portfolio/              # Configuration Django principale
│   ├── settings.py         # Configuration Django
│   └── urls.py             # Routes principales
├── accounts/               # App pour authentification
│   ├── templates/accounts/ # Login, logout, dashboard
│   ├── views.py            # LoginView, LogoutView
│   └── urls.py
├── trading_accounts/       # App pour gestion des comptes de trading
│   ├── models.py           # TradingAccount, TradingPortfolio, Position,
│   │                       # TradingTransaction, CashMovementRecord,
│   │                       # BrokerInstrument, TradingAccountSyncJob
│   ├── broker_service.py   # Orchestration synchronisation broker
│   ├── sync_jobs.py        # Worker de synchronisation (progression par étapes)
│   ├── encryption.py       # Chiffrement Fernet des identifiants broker
│   ├── key_manager.py      # Clé maîtresse (fichier de clé, premier lancement)
│   ├── management/commands/reencrypt_secrets.py  # Rechiffrement des secrets
│   ├── views.py            # CRUD, synchro, page de progression
│   ├── urls.py
│   ├── templates/trading_accounts/
│   │   ├── account_list.html / account_form.html / account_confirm_delete.html
│   │   ├── account_manage.html   # Page unique de gestion d'un compte broker
│   │   ├── position_list.html
│   │   ├── transaction_list.html   # Transactions avec noms d'instruments
│   │   ├── currency_charts.html
│   │   └── sync_progress.html      # Progression de synchro par étapes
│   └── migrations/
├── templates/
│   └── base.html           # Template de base
├── packages/connectors/    # Connecteurs broker (palettes installables)
│   ├── connector/          # Contrat commun (connectors-contract)
│   ├── degiro_api/         # Connecteur Degiro (API.md, README.md)
│   ├── boursedirect_api/
│   └── etoro_api/
├── static/                 # Fichiers statiques (CSS, JS, images)
├── manage.py
├── setup_platforms.py      # Plateformes supportées (SupportedPlatform)
├── setup_admin.py          # Création admin en CLI (optionnel, tunnel /setup/ disponible)
├── pyproject.toml          # Métadonnées et dépendances (uv)
├── TRADING_ACCOUNTS_DOC.md # Documentation détaillée de l'app trading
├── run.sh / run.bat        # Scripts de démarrage
└── README.md               # Cette documentation
```

## 🔧 Configuration

### Changer le secret key (important pour la production)

Le `SECRET_KEY` Django est désormais dérivé automatiquement du fichier de clé
maîtresse (voir « Clé maîtresse de chiffrement » ci-dessus). Pour utiliser une
clé de signature indépendante, définissez la variable d'environnement
`DJANGO_SECRET_KEY` — plus besoin de modifier `portfolio/settings.py`.

### Modifier le mot de passe admin

```bash
source venv/bin/activate
python manage.py changepassword admin
```

### Créer un nouvel utilisateur

```bash
source venv/bin/activate
python manage.py createsuperuser
```

## 🧪 Tester l'application

Exécuter la suite complète:

```bash
uv run python manage.py test
```

Exécuter les tests du connecteur Degiro:

```bash
uv run --with pytest --with pytest-asyncio python -m pytest packages/connectors/degiro_api/tests/ -q
```

Vérifier la configuration et les migrations Django:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
```

Lancer le serveur pour un test manuel:

```bash
python manage.py runserver
```

Puis accédez à [http://localhost:8000/login/](http://localhost:8000/login/)

## 📝 Notes

- La base de données SQLite (`db.sqlite3`) est créée automatiquement
- Les migrations Django sont appliquées automatiquement
- Tous les utilisateurs créés sont des administrateurs par défaut
- Pour la production, définissez `DJANGO_DEBUG=0` et restreignez
  `DJANGO_ALLOWED_HOSTS` (voir « Déploiement sécurisé » ci-dessus)

## ⚙️ Dépendances

- Django 4.2.11
- Python 3.11+
- python-dotenv (optionnel, pour les variables d'environnement)

## 📚 Ressources

- [Documentation détaillée de l'app trading](TRADING_ACCOUNTS_DOC.md)
- [Connecteur Degiro — API](packages/connectors/degiro_api/API.md)
- [Connecteur Degiro — README](packages/connectors/degiro_api/README.md)
- [Documentation Django](https://docs.djangoproject.com/)
- [Django Authentication](https://docs.djangoproject.com/en/4.2/topics/auth/)
- [Django Admin](https://docs.djangoproject.com/en/4.2/ref/contrib/admin/)

## 💡 Tips

- Utilisez `python manage.py shell` pour accéder à la console Django
- Consultez `python manage.py help` pour voir toutes les commandes disponibles
- Pour développer, laissez le serveur tourner avec `runserver`

---

**Application créée avec Django 4.2.11** ✨
