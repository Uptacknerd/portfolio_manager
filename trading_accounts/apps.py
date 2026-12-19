from django.apps import AppConfig


class TradingAccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'trading_accounts'
    verbose_name = 'Comptes de Trading'

    def ready(self):
        # Register the SQLite WAL signal handler (idempotent: the receiver
        # only applies to sqlite connections).
        from portfolio import db  # noqa: F401
