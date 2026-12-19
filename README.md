# Portfolio Manager - Django Application

A Django web application with login/password authentication.

## 📋 Features

- ✅ Login page with secure authentication
- ✅ First-launch setup wizard (`/setup/`) creating the admin account
- ✅ Built-in Django admin panel
- ✅ Logout and session management
- ✅ Modern, responsive interface
- ✅ Authentication-protected pages
- ✅ **Trading Accounts CRUD**: Manage accounts across different platforms (Degiro, eToro, Bourse Direct, etc.)
- ✅ **Broker synchronization**: positions, transactions and cash movements (dividends, taxes, cash-in/out) with a step-by-step progress page
- ✅ **Instrument reference**: names and marketplaces resolved from broker identifiers
- ✅ Dashboard with configurable sections

## 🚀 Installation

### 1. Create a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate  # On Linux/Mac
# or
venv\Scripts\activate  # On Windows
```

### 2. Install the dependencies

The broker connectors live in `packages/connectors/` of this repository:

```bash
python -m pip install -e packages/connectors/connector -e packages/connectors/degiro_api -e packages/connectors/boursedirect_api -e packages/connectors/etoro_api
python -m pip install -e ".[test]"
```

For an installation without the test dependencies, use `python -m pip install -e .`.

### 3. Start the server and configure the application

```bash
./run.sh          # Linux/Mac
run.bat           # Windows
```

On first launch, a **setup wizard** (`/setup/`) is displayed
automatically. It guides you through, without any CLI command:

1. **Database initialization** (applying migrations);
2. **Administrator account creation** (username, email, password);
3. **Status of the detected trading platforms** (Degiro, Bourse Direct,
   eToro) based on the installed connectors.

> The `python manage.py migrate`, `python setup_admin.py` and
> `python setup_platforms.py` commands remain available for automated
> deployments, but are no longer needed for normal use.

### 4. Access the application

**With the provided script:**
```bash
./run.sh          # Linux/Mac
run.bat           # Windows
```

**Or manually:**
```bash
source .venv/bin/activate  # Activate the venv
python manage.py runserver
```

## 🌐 Accessing the application

Once the server is running, go to:

- **Login page**: [http://localhost:8000/login/](http://localhost:8000/login/)
- **Admin panel**: [http://localhost:8000/admin/](http://localhost:8000/admin/)
- **Dashboard**: [http://localhost:8000/dashboard/](http://localhost:8000/dashboard/)
- **Trading accounts management**: [http://localhost:8000/trading-accounts/](http://localhost:8000/trading-accounts/)

### Encryption master key (key file)

On first launch, the application generates a random 32-byte master key
(`secrets.token_bytes`) and writes it to a dedicated key file, **outside
the repository**, with restrictive permissions (0600):

| OS | Default location |
|----|------------------------|
| Linux | `~/.local/share/portfolio-manager/secret.key` |
| macOS | `~/Library/Application Support/portfolio-manager/secret.key` |
| Windows | `%APPDATA%\portfolio-manager\secret.key` |

This master key is used to:

1. **encrypt at rest** broker credentials, passwords and session
   tokens (Fernet, via `trading_accounts/encryption.py`);
2. **envelope-encrypt** everything stored in the OS keyring
   (OS Keyring): a raw dump of the keyring reveals only ciphertext, unusable
   without the key file;
3. **derive the Django `SECRET_KEY`** (session cookie signing, CSRF
   tokens, password reset links) via PBKDF2 — the raw master key
   is never exposed.

Encryption key resolution order:

1. `BROKER_ENCRYPTION_KEY` (environment variable, base64, 32 bytes) —
   for deployments managed by a secrets manager;
2. the key file (created on first launch if it is missing).

Related environment variables:

- `PORTFOLIO_KEY_FILE`: custom path for the key file;
- `DJANGO_SECRET_KEY`: forces an independent Django signing key;
- `DJANGO_DEBUG`: `1` by default (development); set `0` in production;
- `DJANGO_ALLOWED_HOSTS`: comma-separated host list
  (`*` by default, to be restricted in production, e.g. `my-domain.com,www.my-domain.com`).

### Migrating existing data

After setting up the master key (or after rotating
`BROKER_ENCRYPTION_KEY`), re-encrypt the existing records:

```bash
python manage.py reencrypt_secrets
```

The command decrypts each value with the active master key and
re-encrypts it with that same key. Values that cannot be decrypted (encrypted with an
old lost or rotated key) are reported and left intact: there is
**no fallback to old keys** — only the active master key
decrypts the stored values.

### Broker credential encryption key (managed deployments)

For production deployments, set `BROKER_ENCRYPTION_KEY` with a
random Fernet key and store it in a secrets manager (or, at
minimum, in the service environment), separately from the database.
Generate it with:

```bash
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Inject the same key into every Django process and every synchronization
worker. Keep a protected backup: changing or losing this key
makes already-encrypted secrets unreadable. After rotating the key, re-encrypt
the existing records with `python manage.py reencrypt_secrets` (see above).

### Threat model limits

The key file on disk protects against **offline theft** (copying
`db.sqlite3`, dumping the OS keyring): without the key file, the data is
unusable. It does **not** protect against a malicious application
running under the same user account (which could read the key file);
for this threat, prefer `BROKER_ENCRYPTION_KEY` injected by an external
secrets manager over the key file.

## 📁 Project structure

```
portfolio manager - monorepo/
├── portfolio/              # Main Django configuration
│   ├── settings.py         # Django configuration
│   └── urls.py             # Main routes
├── accounts/               # Authentication app
│   ├── views.py            # LoginView, LogoutView, dashboard
│   ├── setup_views.py      # First-launch setup wizard (/setup/)
│   └── urls.py
├── trading_accounts/       # Trading accounts management app
│   ├── models.py           # TradingAccount, TradingPortfolio, Position,
│   │                       # TradingTransaction, CashMovementRecord,
│   │                       # BrokerInstrument, TradingAccountSyncJob
│   ├── broker_service.py   # Broker synchronization orchestration
│   ├── sync_jobs.py        # Synchronization worker (step-by-step progress)
│   ├── encryption.py       # Fernet encryption of broker credentials
│   ├── key_manager.py      # Master key (key file, first launch)
│   ├── management/commands/reencrypt_secrets.py  # Secret re-encryption
│   ├── views.py            # CRUD, sync, progress page
│   ├── urls.py
│   ├── templates/trading_accounts/
│   │   ├── account_list.html / account_form.html / account_confirm_delete.html
│   │   ├── account_manage.html   # Single page to manage a broker account
│   │   ├── position_list.html
│   │   ├── transaction_list.html   # Transactions with instrument names
│   │   ├── currency_charts.html
│   │   └── sync_progress.html      # Step-by-step sync progress
│   └── migrations/
├── templates/              # Django templates (base, accounts, trading_accounts)
│   └── base.html           # Base template
├── docs/                   # Technical and user manuals
├── packages/connectors/    # Broker connectors (installable packages)
│   ├── connector/          # Common contract (connectors-contract)
│   ├── degiro_api/         # Degiro connector (API.md, README.md)
│   ├── boursedirect_api/
│   └── etoro_api/
├── packages/collectors/    # Data collectors (investing_api)
├── static/                 # Static files (CSS, JS, images)
├── manage.py
├── setup_platforms.py      # Supported platforms (SupportedPlatform)
├── setup_admin.py          # CLI admin creation (optional, /setup/ wizard available)
├── pyproject.toml          # Metadata and dependencies (uv)
├── TRADING_ACCOUNTS_DOC.md # Detailed documentation for the trading app
├── run.sh / run.bat        # Startup scripts
└── README.md               # This documentation
```

## 🔧 Configuration

### Changing the secret key (important for production)

The Django `SECRET_KEY` is now derived automatically from the master key
file (see "Encryption master key" above). To use an independent
signing key, set the `DJANGO_SECRET_KEY` environment
variable — no need to modify `portfolio/settings.py` anymore.

### Changing the admin password

```bash
source venv/bin/activate
python manage.py changepassword admin
```

### Creating a new user

```bash
source venv/bin/activate
python manage.py createsuperuser
```

## 🧪 Testing the application

Run the full test suite:

```bash
uv run python manage.py test
```

Run the Degiro connector tests:

```bash
uv run --with pytest --with pytest-asyncio python -m pytest packages/connectors/degiro_api/tests/ -q
```

Check the Django configuration and migrations:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
```

Start the server for a manual test:

```bash
python manage.py runserver
```

Then go to [http://localhost:8000/login/](http://localhost:8000/login/)

## 📝 Notes

- The SQLite database (`db.sqlite3`) is created automatically
- Django migrations are applied automatically
- The first-launch wizard creates a single superuser account
- For production, set `DJANGO_DEBUG=0` and restrict
  `DJANGO_ALLOWED_HOSTS` (see "Secure deployment" above)

## ⚙️ Dependencies

- Django 5.2.20
- Python 3.11+
- cryptography (Fernet encryption of broker secrets)
- python-dotenv (environment variables)
- Local packages: `connectors-contract`, `degiro-api`, `boursedirect-api`,
  `etoro-api`, `investing-api` (see `pyproject.toml`)

## 📚 Resources

- [Detailed documentation for the trading app](TRADING_ACCOUNTS_DOC.md)
- [Degiro connector — API](packages/connectors/degiro_api/API.md)
- [Degiro connector — README](packages/connectors/degiro_api/README.md)
- [Django documentation](https://docs.djangoproject.com/)
- [Django Authentication](https://docs.djangoproject.com/en/5.2/topics/auth/)
- [Django Admin](https://docs.djangoproject.com/en/5.2/ref/contrib/admin/)

## 💡 Tips

- Use `python manage.py shell` to access the Django console
- Check `python manage.py help` to see all available commands
- For development, keep the server running with `runserver`

---

**Application built with Django 5.2.20** ✨
