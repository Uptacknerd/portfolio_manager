# Test Report

## Results

- 170 tests pass with Django 5.2.20 and Python 3.14.
- `manage.py check` reports no issues.
- `makemigrations --check --dry-run` detects no missing changes.
- Coverage was not measured.

## Functional coverage

The suite covers the authentication views, the first-launch setup wizard,
trading accounts, forms, permissions, administration, positions,
transactions, encryption, the master key manager, platform connectors,
Degiro and eToro integrations, broker login challenges (2FA, SMS, in-app,
captcha) and synchronization.

The history views verify per-owner separation, the global view,
the per-account view and pagination. The synchronization tests check the
conversion of broker data, transaction idempotence and the removal of
positions that have become absent.
The transactional synchronization flows verify the full and
incremental modes, their start dates, deduplication and broker errors.
The single-page account management view verifies its actions (account
update, credentials, connection test, portfolio discovery, sync).
The Django Admin list also verifies the presence of the actions and their triggering.

## Running

With the application's virtual environment:

```bash
uv run python manage.py test
python manage.py check
python manage.py makemigrations --check --dry-run
```

The suite uses the Django test runner and `unittest`. The coverage report was not
recomputed in this environment.
