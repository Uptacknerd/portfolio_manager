# ruff: noqa: RUF012
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from setup_platforms import SupportedPlatform

from .encryption import decrypt_value, encrypt_value, is_encrypted


class TradingAccount(models.Model):
    """Compte de trading utilisateur."""
    
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='trading_accounts',
        help_text="Utilisateur propriétaire du compte"
    )
    name = models.CharField(
        max_length=100,
        help_text="Nom descriptif du compte (ex: Mon Binance, Trading Pro)"
    )
    platform = models.CharField(
        max_length=20,
        choices=[(platform.code, platform.display_name) for platform in SupportedPlatform],
        help_text="Plateforme de trading"
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Le compte est-il actif?"
    )
    
    # Broker credentials (encrypted)
    _broker_username = models.TextField(
        blank=True,
        db_column='broker_username',
        help_text="Identifiant broker chiffré"
    )
    _broker_password = models.TextField(
        blank=True,
        db_column='broker_password',
        help_text="Mot de passe broker (chiffré)"
    )
    
    # Session management (encrypted)
    _session_token = models.TextField(
        blank=True,
        db_column='session_token',
        help_text="Token de session broker (chiffré)"
    )
    session_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Date d'expiration de la session"
    )
    last_sync_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Dernière synchronisation des positions"
    )
    cash_balances = models.JSONField(default=dict, blank=True)
    portfolio_snapshot_at = models.DateTimeField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = "Compte de trading"
        verbose_name_plural = "Comptes de trading"
        unique_together = ('user', 'name', 'platform')
        indexes = [
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['platform'], name='trading_account_platform_idx'),
        ]
    
    def __str__(self) -> str:
        return f"{self.name} ({self.platform_name})"

    @property
    def platform_name(self) -> str:
        """Nom lisible de la plateforme enregistrée sur ce compte."""
        try:
            return SupportedPlatform[self.platform].display_name
        except KeyError:
            return self.platform
    
    def clean(self) -> None:
        """Valide l'unicité du compte par utilisateur."""
        # Vérifier qu'un utilisateur est assigné
        if not self.user_id:
            raise ValidationError("L'utilisateur est obligatoire.")
        
        # Vérifier qu'un utilisateur n'a pas deux comptes avec le même nom sur la même plateforme
        if TradingAccount.objects.filter(
            user_id=self.user_id,
            name=self.name,
            platform=self.platform
        ).exclude(pk=self.pk).exists():
            raise ValidationError(
                f"Vous avez déjà un compte nommé '{self.name}' sur {self.platform_name}"
            )
    
    # --- Encrypted field accessors ---

    @property
    def broker_username(self) -> str:
        if not self._broker_username:
            return ""
        if not is_encrypted(self._broker_username):
            # Keep existing plaintext values readable until they are replaced.
            return self._broker_username
        return decrypt_value(self._broker_username)

    @broker_username.setter
    def broker_username(self, value: str) -> None:
        self._broker_username = encrypt_value(value) if value else ""
    
    @property
    def broker_password(self) -> str:
        """Decrypt and return the broker password."""
        if not self._broker_password:
            return ""
        if not is_encrypted(self._broker_password):
            # Legacy plaintext value - return as-is (should be migrated)
            return self._broker_password
        return decrypt_value(self._broker_password)
    
    @broker_password.setter
    def broker_password(self, value: str) -> None:
        """Encrypt and store the broker password."""
        if not value:
            self._broker_password = ""
        else:
            self._broker_password = encrypt_value(value)
    
    @property
    def session_token(self) -> str:
        """Decrypt and return the session token."""
        if not self._session_token:
            return ""
        if not is_encrypted(self._session_token):
            return self._session_token
        return decrypt_value(self._session_token)
    
    @session_token.setter
    def session_token(self, value: str) -> None:
        """Encrypt and store the session token."""
        if not value:
            self._session_token = ""
        else:
            self._session_token = encrypt_value(value)
    
    @property
    def has_valid_session(self) -> bool:
        """Check if the account has a non-expired session token."""
        if not self._session_token:
            return False
        if self.session_expires_at is None:
            return True  # No expiry set, assume valid
        return timezone.now() < self.session_expires_at
    
    @property
    def has_credentials(self) -> bool:
        """Check if broker credentials are configured."""
        return bool(self.broker_username and self._broker_password)


class TradingPortfolio(models.Model):
    """A broker portfolio held within a credential-bearing trading account."""

    account = models.ForeignKey(
        TradingAccount,
        on_delete=models.CASCADE,
        related_name="portfolios",
    )
    broker_portfolio_id = models.CharField(max_length=100, blank=True)
    name = models.CharField(max_length=150)
    account_type = models.CharField(max_length=50, blank=True)
    asset_count = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    cash_balances = models.JSONField(default=dict, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["account__name", "name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "broker_portfolio_id"],
                condition=~models.Q(broker_portfolio_id=""),
                name="unique_broker_portfolio_per_account",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.account.name} — {self.name}"


class CashMovementRecord(models.Model):
    """Mouvement de caisse Degiro normalisé (dividende, impôt, dépôt, retrait).

    Synchronisé depuis le grand livre de caisse du broker
    (``accountoverview``). Contrairement aux transactions de trading, ces
    mouvements ne portent pas de type numérique : leur catégorie est
    déduite du libellé multilingue par le connecteur
    (``degiro_api.cash_classification``). Les mouvements internes
    (sweeps) ne sont pas stockés.
    """

    class Kind(models.TextChoices):
        DIVIDEND = "DIVIDEND", "Dividende"
        DIVIDEND_TAX = "DIVIDEND_TAX", "Impôt sur dividende"
        CASHIN = "CASHIN", "Cash-in"
        CASHOUT = "CASHOUT", "Cash-out"
        FEE = "FEE", "Frais"
        INTEREST = "INTEREST", "Intérêts"
        FX = "FX", "Change"
        UNKNOWN = "UNKNOWN", "Inconnu"

    portfolio = models.ForeignKey(
        TradingPortfolio,
        on_delete=models.CASCADE,
        related_name="cash_movements",
        help_text="Portefeuille concerné",
    )
    broker_movement_id = models.CharField(
        max_length=100,
        help_text="Identifiant du mouvement de caisse chez le broker",
    )
    timestamp = models.DateTimeField(
        db_index=True,
        help_text="Date du mouvement chez le broker",
    )
    kind = models.CharField(
        max_length=15,
        choices=Kind.choices,
        default=Kind.UNKNOWN,
        db_index=True,
        help_text="Catégorie déduite du libellé du mouvement",
    )
    description = models.CharField(
        max_length=500,
        blank=True,
        help_text="Libellé brut du mouvement (langue du compte broker)",
    )
    currency = models.CharField(
        max_length=10,
        help_text="Devise du mouvement (ISO 4217)",
    )
    amount = models.DecimalField(
        max_digits=20,
        decimal_places=8,
        help_text="Montant signé dans la devise du mouvement",
    )
    amount_in_base = models.DecimalField(
        max_digits=20,
        decimal_places=8,
        null=True,
        blank=True,
        help_text="Montant converti dans la devise de base (null si taux indisponible)",
    )
    base_currency = models.CharField(
        max_length=10,
        blank=True,
        help_text="Devise de base du compte au moment de la synchronisation",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp", "-id"]
        verbose_name = "Mouvement de caisse"
        verbose_name_plural = "Mouvements de caisse"
        constraints = [
            models.UniqueConstraint(
                fields=["portfolio", "broker_movement_id"],
                name="unique_broker_cash_movement_per_portfolio",
            ),
        ]
        indexes = [
            models.Index(
                fields=["portfolio", "-timestamp"],
                name="trading_cash_port_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.amount} {self.currency} ({self.timestamp:%Y-%m-%d})"

    @property
    def account(self) -> TradingAccount:
        """Return the broker account that owns this movement's portfolio."""
        return self.portfolio.account


class BrokerInstrument(models.Model):
    """Référence globale d'instrument chez un broker (nom, ticker, place de marché).

    Les transactions et positions ne portent que l'identifiant d'instrument
    du broker (``broker_instrument_id``) ; cette table associe cet
    identifiant au nom lisible et à la place de marché correspondante.
    La table est globale (tous portefeuilles confondus) mais cloisonnée par
    broker : le même identifiant chez Degiro et eToro désigne deux
    instruments distincts.
    """

    platform = models.CharField(
        max_length=20,
        choices=[(platform.code, platform.display_name) for platform in SupportedPlatform],
        help_text="Broker émetteur de cet identifiant d'instrument",
    )
    broker_instrument_id = models.CharField(
        max_length=100,
        help_text="Identifiant de l'instrument chez le broker",
    )
    name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Nom de l'instrument",
    )
    ticker = models.CharField(
        max_length=50,
        blank=True,
        help_text="Symbole boursier (ex: FORM)",
    )
    isin = models.CharField(
        max_length=20,
        blank=True,
        help_text="Code ISIN",
    )
    currency = models.CharField(
        max_length=10,
        blank=True,
        help_text="Devise de cotation de l'instrument (ISO 4217)",
    )
    market_name = models.CharField(
        max_length=100,
        blank=True,
        help_text="Nom de la place de marché (ex: Euronext Paris)",
    )
    market_mic = models.CharField(
        max_length=10,
        blank=True,
        help_text="Code MIC de la place de marché (ex: XPAR)",
    )
    market_country = models.CharField(
        max_length=2,
        blank=True,
        help_text="Pays de la place de marché (ISO 3166-1 alpha-2)",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "platform"]
        verbose_name = "Instrument broker"
        verbose_name_plural = "Instruments broker"
        constraints = [
            models.UniqueConstraint(
                fields=["platform", "broker_instrument_id"],
                name="unique_broker_instrument_per_platform",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name or self.broker_instrument_id} ({self.platform})"


class TradingAccountSyncJob(models.Model):
    """Background synchronization task and its temporary auth challenge."""

    class Kind(models.TextChoices):
        POSITIONS = 'positions', 'Positions'
        TRANSACTIONS_FULL = 'transactions_full', 'Transactions complètes'
        TRANSACTIONS_INCREMENTAL = 'transactions_incremental', 'Transactions incrémentales'
        ORDER = 'orders', 'Ordres'

    class Status(models.TextChoices):
        QUEUED = 'queued', 'En attente'
        RUNNING = 'running', 'En cours'
        AWAITING_AUTH = 'awaiting_auth', 'Authentification requise'
        SUCCEEDED = 'succeeded', 'Terminée'
        FAILED = 'failed', 'Échec'

    class Stage(models.TextChoices):
        """Étapes successives d'une synchronisation, affichées dans l'UI."""
        CONNECT = 'connect', 'Connexion au broker'
        POSITIONS = 'positions', 'Positions'
        DOWNLOAD = 'download', 'Téléchargement des ordres et transactions'
        TRANSACTIONS = 'transactions', 'Enregistrement des transactions'
        CASH_MOVEMENTS = 'cash_movements', 'Mouvements de cash'
        INSTRUMENTS = 'instruments', 'Instruments'
        DONE = 'done', 'Terminé'

    account = models.ForeignKey(
        TradingAccount,
        on_delete=models.CASCADE,
        related_name='sync_jobs',
    )
    kind = models.CharField(max_length=32, choices=Kind.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    progress_message = models.CharField(max_length=255, default='Synchronisation en attente…')
    progress_percent = models.PositiveSmallIntegerField(default=0)
    stage = models.CharField(
        max_length=20,
        choices=Stage.choices,
        blank=True,
        help_text="Étape de synchronisation en cours, affichée dans la page de progression",
    )
    error_message = models.TextField(blank=True)
    auth_error = models.TextField(blank=True)
    origin_url = models.CharField(max_length=2048, default='/broker-accounts/')
    positions_synced = models.PositiveIntegerField(null=True, blank=True)
    transactions_synced = models.PositiveIntegerField(null=True, blank=True)
    orders_synced = models.PositiveIntegerField(null=True, blank=True)
    challenge_method = models.CharField(max_length=32, blank=True)
    captcha_site_key = models.CharField(max_length=255, blank=True)
    captcha_image_data = models.TextField(blank=True)
    _challenge_state = models.TextField(blank=True, db_column='challenge_state')
    _pending_auth_code = models.TextField(blank=True, db_column='pending_auth_code')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['status', 'created_at'])]

    @property
    def challenge_state(self) -> str:
        if not self._challenge_state:
            return ''
        return decrypt_value(self._challenge_state)

    @challenge_state.setter
    def challenge_state(self, value: str) -> None:
        self._challenge_state = encrypt_value(value) if value else ''

    @property
    def pending_auth_code(self) -> str:
        """2FA code submitted by the user, stored encrypted until the worker
        forwards it to the broker connector (Bourse Direct resume path)."""
        if not self._pending_auth_code:
            return ''
        return decrypt_value(self._pending_auth_code)

    @pending_auth_code.setter
    def pending_auth_code(self, value: str) -> None:
        self._pending_auth_code = encrypt_value(value) if value else ''


class Position(models.Model):
    """Position détenue dans un compte de trading.

    Synced from the broker API. The ``broker_position_id`` field stores
    the broker's internal identifier for the instrument (e.g. Degiro's
    ``product id``), allowing upsert on sync.
    """

    portfolio = models.ForeignKey(
        TradingPortfolio,
        on_delete=models.CASCADE,
        related_name='positions',
        help_text="Portefeuille propriétaire"
    )
    broker_position_id = models.CharField(
        max_length=100,
        help_text="Identifiant de la position chez le broker"
    )
    instrument_id = models.CharField(
        max_length=100,
        blank=True,
        help_text="Identifiant de l'instrument (produit) chez le broker"
    )
    name = models.CharField(
        max_length=255,
        help_text="Nom de l'instrument"
    )
    ticker = models.CharField(
        max_length=50,
        blank=True,
        help_text="Symbole boursier (ex: AIRLIDA)"
    )
    isin = models.CharField(
        max_length=20,
        blank=True,
        help_text="Code ISIN"
    )
    market = models.CharField(
        max_length=50,
        blank=True,
        help_text="Marché / bourse (ex: Euronext Paris)"
    )
    currency = models.CharField(
        max_length=10,
        default='EUR',
        help_text="Devise de la position (ISO 4217)"
    )
    quantity = models.DecimalField(
        max_digits=18,
        decimal_places=8,
        help_text="Quantité détenue"
    )
    current_price = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Prix unitaire actuel"
    )
    market_value = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Valeur marchande totale (quantité × prix)"
    )
    average_cost = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Prix de revient moyen unitaire"
    )
    unrealized_pl = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Plus/moins-value latente (devise de base)"
    )
    unrealized_pl_percent = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Plus/moins-value latente en %"
    )
    weight_percent = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Poids dans le portfolio (%)"
    )
    last_updated = models.DateTimeField(
        auto_now=True,
        help_text="Dernière mise à jour depuis le broker"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-market_value', 'name']
        verbose_name = "Position"
        verbose_name_plural = "Positions"
        unique_together = ('portfolio', 'broker_position_id')
        indexes = [
            models.Index(
                fields=['portfolio', '-market_value'],
                name='trading_acc_portfol_bdd045_idx',
            ),
            models.Index(fields=['isin']),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.quantity} {self.currency})"

    @property
    def account(self) -> TradingAccount:
        """Return the broker account that owns this position's portfolio."""
        return self.portfolio.account


class TradingTransaction(models.Model):
    """Transaction exécutée dans un portefeuille de trading."""

    class Kind(models.TextChoices):
        BUY = "BUY", "Achat"
        SELL = "SELL", "Vente"
        DIVIDEND = "DIVIDEND", "Dividende"
        CASHIN = "CASHIN", "Cash-in"
        CASHOUT = "CASHOUT", "Cash-out"
        OTHER = "OTHER", "Autre"

    class Side(models.TextChoices):
        BUY = "BUY", "Achat"
        SELL = "SELL", "Vente"
        OTHER = "OTHER", "Autre"

    portfolio = models.ForeignKey(
        TradingPortfolio,
        on_delete=models.CASCADE,
        related_name="transactions",
        help_text="Portefeuille concerné",
    )
    timestamp = models.DateTimeField(
        db_index=True,
        help_text="Date et heure de la transaction chez le broker",
    )
    broker_transaction_id = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Identifiant de transaction fourni par le broker",
    )
    broker_instrument_id = models.CharField(
        max_length=100,
        blank=True,
        help_text="Identifiant de l'instrument chez le broker",
    )
    side = models.CharField(
        max_length=5,
        choices=Side.choices,
        default=Side.OTHER,
        help_text="Sens de la transaction",
    )
    kind = models.CharField(
        max_length=10,
        choices=Kind.choices,
        default=Kind.OTHER,
        db_index=True,
        help_text="Type normalisé de la transaction",
    )
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    price = models.DecimalField(
        max_digits=20,
        decimal_places=8,
        help_text="Prix unitaire d'achat ou de vente",
    )
    currency = models.CharField(
        max_length=10,
        help_text="Devise de la transaction",
    )
    currency_exchange_fee = models.DecimalField(
        max_digits=20,
        decimal_places=8,
        null=True,
        blank=True,
        help_text="Frais de change appliqués à la transaction",
    )
    exchange_rate = models.DecimalField(
        max_digits=20,
        decimal_places=10,
        null=True,
        blank=True,
        help_text="Taux de change appliqué à la transaction",
    )
    broker_transaction_fee = models.DecimalField(
        max_digits=20,
        decimal_places=8,
        null=True,
        blank=True,
        help_text="Frais de transaction facturés par le broker",
    )
    broker_transaction_fee_currency = models.CharField(
        max_length=10,
        blank=True,
        help_text="Devise des frais de transaction du broker",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp", "-id"]
        verbose_name = "Transaction de trading"
        verbose_name_plural = "Transactions de trading"
        constraints = [
            models.UniqueConstraint(
                fields=["portfolio", "broker_transaction_id"],
                condition=(
                    models.Q(broker_transaction_id__isnull=False)
                    & ~models.Q(broker_transaction_id="")
                ),
                name="unique_broker_transaction_per_portfolio",
            ),
        ]
        indexes = [
            models.Index(
                fields=["portfolio", "-timestamp"],
                name="trading_tx_portfolio_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"{self.get_side_display()} {self.quantity} {self.broker_instrument_id} "
            f"({self.timestamp:%Y-%m-%d})"
        )

    @property
    def account(self) -> TradingAccount:
        """Return the broker account that owns this transaction's portfolio."""
        return self.portfolio.account


OPEN_ORDER_STATUSES = frozenset(
    {
        "created",
        "market.new",
        "on_the_market",
        "on_the_trigger",
        "to_send_to_flush",
    }
)
CLOSED_ORDER_STATUS_SUFFIXES = (".filled", ".cancel")


def is_open_order_status(status: str) -> bool:
    """Return True when a broker order status means the order is still open.

    Any status ending in ``.filled`` or ``.cancel`` is considered terminal.
    Unknown statuses are treated as open so that in-progress orders are never
    hidden from the user.

    Args:
        status: Raw broker status string (e.g. ``"on_the_market"``).

    Returns:
        True if the order should be considered open, False otherwise.
    """
    normalized = (status or "").strip().lower()
    if not normalized:
        return True
    if normalized in OPEN_ORDER_STATUSES:
        return True
    return not normalized.endswith(CLOSED_ORDER_STATUS_SUFFIXES)


class BrokerOrder(models.Model):
    """Ordre en cours ou exécuté dans un portefeuille de trading."""

    class Side(models.TextChoices):
        BUY = "BUY", "Achat"
        SELL = "SELL", "Vente"

    portfolio = models.ForeignKey(
        TradingPortfolio,
        on_delete=models.CASCADE,
        related_name="orders",
        help_text="Portefeuille concerné",
    )
    broker_order_id = models.CharField(
        max_length=100,
        blank=True,
        help_text="Identifiant de l'ordre fourni par le broker (uuid)",
    )
    side = models.CharField(
        max_length=5,
        choices=Side.choices,
        default=Side.BUY,
        help_text="Sens de l'ordre",
    )
    order_type = models.CharField(
        max_length=20,
        blank=True,
        help_text="Type d'ordre (limit, market, stop, TAL…)",
    )
    status = models.CharField(
        max_length=32,
        blank=True,
        help_text="Statut brut de l'ordre chez le broker",
    )
    is_open = models.BooleanField(
        default=True,
        db_index=True,
        help_text="True tant que l'ordre est en cours d'exécution",
    )
    instrument_name = models.CharField(max_length=255, blank=True)
    isin = models.CharField(max_length=20, blank=True)
    ticker = models.CharField(max_length=50, blank=True)
    currency = models.CharField(max_length=10, blank=True)
    mic = models.CharField(max_length=20, blank=True)
    quantity_asked = models.DecimalField(
        max_digits=20, decimal_places=8, null=True, blank=True
    )
    quantity_left = models.DecimalField(
        max_digits=20, decimal_places=8, null=True, blank=True
    )
    quantity_traded = models.DecimalField(
        max_digits=20, decimal_places=8, null=True, blank=True
    )
    limit_price = models.DecimalField(
        max_digits=20, decimal_places=8, null=True, blank=True
    )
    stop_price = models.DecimalField(
        max_digits=20, decimal_places=8, null=True, blank=True
    )
    execution_price = models.DecimalField(
        max_digits=20, decimal_places=8, null=True, blank=True
    )
    settlement = models.CharField(max_length=10, blank=True)
    creation_date = models.DateTimeField(null=True, blank=True)
    validity_date = models.DateTimeField(null=True, blank=True)
    execution_date = models.DateTimeField(null=True, blank=True)
    is_cancellable = models.BooleanField(default=False)
    last_sync_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creation_date", "-id"]
        verbose_name = "Ordre"
        verbose_name_plural = "Ordres"
        constraints = [
            models.UniqueConstraint(
                fields=["portfolio", "broker_order_id"],
                condition=(
                    models.Q(broker_order_id__isnull=False)
                    & ~models.Q(broker_order_id="")
                ),
                name="unique_broker_order_per_portfolio",
            ),
        ]
        indexes = [
            models.Index(
                fields=["portfolio", "is_open"],
                name="broker_order_portfolio_open",
            ),
        ]

    def __str__(self) -> str:
        instrument = self.instrument_name or self.ticker or self.broker_order_id
        return f"{self.get_side_display()} {instrument} ({self.status or 'statut inconnu'})"

    @property
    def account(self) -> TradingAccount:
        """Return the broker account that owns this order's portfolio."""
        return self.portfolio.account
