# ruff: noqa: RUF012
import json
import time
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from importlib import import_module

from cryptography.fernet import InvalidToken
from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db.models import OuterRef, Q, Subquery
from django.http import HttpRequest, HttpResponseBase, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import CreateView, DeleteView, ListView, View

from setup_platforms import SupportedPlatform

from .broker_service import (
    LoginResult,
    discover_boursedirect_portfolios,
    discover_degiro_portfolios,
    discover_etoro_portfolios,
    login_to_broker,
    store_boursedirect_portfolios,
    store_degiro_portfolios,
    store_etoro_portfolios,
)
from .encryption import decrypt_value, encrypt_value
from .models import (
    BrokerInstrument,
    BrokerOrder,
    CashMovementRecord,
    Position,
    TradingAccount,
    TradingAccountSyncJob,
    TradingPortfolio,
    TradingTransaction,
)
from .sync_jobs import enqueue_sync_job

# Plateformes dont la découverte de portefeuilles est disponible.
DISCOVERABLE_PLATFORMS = (
    SupportedPlatform.BOURSE_DIRECT.code,
    SupportedPlatform.DEGIRO.code,
    SupportedPlatform.ETORO.code,
)


def _platform_capabilities(platform_code: str):
    """Return connector capabilities for a platform, with a safe fallback.

    Some clients (e.g. eToro, which authenticates with API keys) cannot be
    instantiated without credentials, so fall back to conservative defaults.
    """
    try:
        module = import_module(SupportedPlatform[platform_code].api_module)
        client_type = next(
            value for name, value in vars(module).items()
            if name.endswith('Client') and isinstance(value, type)
        )
        return client_type().capabilities
    except Exception:  # noqa: BLE001 - display-only fallback
        from connectors_contract import Capabilities

        return Capabilities()


def _transaction_sync_modes(platform_code: str) -> tuple[str, ...] | None:
    """Return the transaction sync modes supported by a platform.

    Returns ``None`` when the capabilities could not be read (client
    instantiation failed, e.g. eToro which requires API keys): callers
    must then treat the modes as unknown and keep the sync actions
    enabled. A non-None tuple is the authoritative capability set.
    """
    if platform_code == SupportedPlatform.ETORO.code:
        # EtoroClient requires API keys, so _platform_capabilities always
        # falls back to defaults for it; its connector does support both
        # transaction sync modes.
        return None
    try:
        return tuple(
            _platform_capabilities(platform_code).transaction_sync_modes
        )
    except Exception:  # noqa: BLE001 - display-only fallback
        return None


def _store_challenge_state(request, account, result: LoginResult):
    """Persist the broker challenge state in the (encrypted) session."""
    if result.challenge_state:
        request.session[f'broker_auth_challenge_{account.pk}'] = encrypt_value(
            json.dumps({"created_at": time.time(), "state": result.challenge_state})
        )


def _pop_challenge_state(request, account) -> dict | None:
    """Consume the stored challenge state, if any and still fresh."""
    encrypted_state = request.session.pop(
        f'broker_auth_challenge_{account.pk}', None
    )
    if not encrypted_state:
        return None
    try:
        saved_challenge = json.loads(decrypt_value(encrypted_state))
        if (
            isinstance(saved_challenge, dict)
            and time.time() - saved_challenge.get('created_at', 0) <= 600
        ):
            return saved_challenge.get('state')
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError):
        return None
    return None


def _render_manage_page(
    request,
    account: TradingAccount,
    *,
    account_form=None,
    credentials_form=None,
    challenge: LoginResult | None = None,
    challenge_action: str = '',
    error_message: str = '',
):
    """Render the single broker account management page."""
    if account_form is None:
        account_form = TradingAccountForm(instance=account)
    if credentials_form is None:
        credentials_form = BrokerCredentialsForm(instance=account)
    sync_modes = _transaction_sync_modes(account.platform)
    return render(request, 'trading_accounts/account_manage.html', {
        'account': account,
        'account_form': account_form,
        'credentials_form': credentials_form,
        'portfolios': account.portfolios.all(),
        'can_discover': account.platform in DISCOVERABLE_PLATFORMS,
        # None means "capabilities unknown" (client not instantiable):
        # keep the buttons enabled rather than guessing.
        'can_sync_full': sync_modes is None or 'full' in sync_modes,
        'can_sync_incremental': (
            sync_modes is None or 'incremental' in sync_modes
        ),
        # Bourse Direct no longer exposes dedicated orders/positions buttons:
        # its transaction sync chains orders, positions and cash internally.
        'can_sync_orders': account.platform == SupportedPlatform.DEGIRO.code,
        'can_sync_positions': False,
        'challenge': challenge,
        'challenge_action': challenge_action,
        'error_message': error_message,
    })


def _safe_origin_url(request):
    referer = request.META.get('HTTP_REFERER', '')
    if referer and url_has_allowed_host_and_scheme(
        referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        from urllib.parse import urlsplit
        parsed = urlsplit(referer)
        if parsed.path.startswith('/') and not parsed.path.startswith('//'):
            return parsed.path + (f'?{parsed.query}' if parsed.query else '')
    return str(reverse_lazy('trading_accounts:account_list'))


def _enqueue_account_sync(request, account, kind):
    if not account.has_credentials:
        messages.error(request, "Configurez d'abord les identifiants broker.")
        return redirect('trading_accounts:account_manage', pk=account.pk)
    job = TradingAccountSyncJob.objects.create(
        account=account,
        kind=kind,
        origin_url=_safe_origin_url(request),
    )
    enqueue_sync_job(job.pk)
    return redirect('trading_accounts:sync_job_detail', pk=job.pk)


class TradingAccountForm(forms.ModelForm):
    """Formulaire pour créer/modifier un compte de trading."""
    
    class Meta:
        model = TradingAccount
        fields = ['name', 'platform', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Ex: Mon Binance, Trading Pro'
            }),
            'platform': forms.Select(attrs={
                'class': 'form-control'
            }),
            'is_active': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            }),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if user is not None:
            # The user field is excluded from the form, so set it before
            # ModelForm runs model validation in is_valid().
            self.instance.user = user
        self.fields['platform'].choices = [
            (platform.code, platform.display_name)
            for platform in SupportedPlatform.available()
        ]


class TradingAccountListView(LoginRequiredMixin, ListView):
    """Liste les comptes de trading de l'utilisateur."""
    
    model = TradingAccount
    template_name = 'trading_accounts/account_list.html'
    context_object_name = 'accounts'
    login_url = 'login'
    
    def get_queryset(self):
        """Retourner uniquement les comptes de l'utilisateur."""
        return TradingAccount.objects.filter(
            user=self.request.user
        ).prefetch_related('portfolios')

    def get_context_data(self, **kwargs):
        """Annotate chaque compte avec ses modes de synchro supportés.

        ``sync_modes`` vaut None quand les capabilities du connecteur sont
        illisibles (client non instantiable sans identifiants) : le template
        garde alors les boutons activés.
        """
        context = super().get_context_data(**kwargs)
        modes_cache: dict = {}
        for account in context['accounts']:
            if account.platform not in modes_cache:
                modes_cache[account.platform] = _transaction_sync_modes(
                    account.platform
                )
            sync_modes = modes_cache[account.platform]
            account.can_sync_full = (
                sync_modes is None or 'full' in sync_modes
            )
            account.can_sync_incremental = (
                sync_modes is None or 'incremental' in sync_modes
            )
        return context


class AllTransactionsView(LoginRequiredMixin, ListView):
    """Historique des transactions de tous les comptes de l'utilisateur."""

    model = TradingTransaction
    template_name = 'trading_accounts/transaction_list.html'
    context_object_name = 'transactions'
    paginate_by = 50
    login_url = 'login'

    def get_queryset(self):
        queryset = TradingTransaction.objects.filter(
            portfolio__account__user=self.request.user
        ).select_related('portfolio', 'portfolio__account')
        queryset = self.annotate_instrument(queryset)
        queryset = self.filter_dates(queryset)
        self.instrument_filter = self.request.GET.get('instrument', '').strip()[:100]
        self.kind_filter = self.request.GET.get('kind', '').strip()
        self.account_filter = self.request.GET.get('account_id', '').strip()
        valid_kinds = {choice[0] for choice in TradingTransaction.Kind.choices}
        if self.instrument_filter:
            # Match either the broker's internal id or the instrument name.
            queryset = queryset.filter(
                Q(broker_instrument_id__icontains=self.instrument_filter)
                | Q(instrument_name__icontains=self.instrument_filter)
            )
        if self.kind_filter in valid_kinds:
            queryset = queryset.filter(kind=self.kind_filter)
        else:
            self.kind_filter = ''
        if self.account_filter.isdigit():
            queryset = queryset.filter(portfolio__account_id=self.account_filter)
        else:
            self.account_filter = ''
        return queryset

    def annotate_instrument(self, queryset):
        """Attach the matching BrokerInstrument row (name + market) per transaction.

        The join is on (platform, broker_instrument_id) so the same broker
        id on different platforms never collides.
        """
        instrument = BrokerInstrument.objects.filter(
            platform=OuterRef('portfolio__account__platform'),
            broker_instrument_id=OuterRef('broker_instrument_id'),
        )
        return queryset.annotate(
            instrument_name=Subquery(instrument.values('name')[:1]),
            instrument_market=Subquery(instrument.values('market_name')[:1]),
        )

    def filter_dates(self, queryset):
        from datetime import date
        self.date_from = self.request.GET.get('date_from', '').strip()
        self.date_to = self.request.GET.get('date_to', '').strip()
        self.date_error = ''
        try:
            if self.date_from:
                date.fromisoformat(self.date_from)
                queryset = queryset.filter(timestamp__date__gte=self.date_from)
            if self.date_to:
                date.fromisoformat(self.date_to)
                queryset = queryset.filter(timestamp__date__lte=self.date_to)
            if self.date_from and self.date_to and self.date_from > self.date_to:
                self.date_error = 'La date de début doit précéder la date de fin.'
                return queryset.none()
        except ValueError:
            self.date_error = 'Format de date invalide.'
            return queryset.none()
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = 'Historique de toutes les transactions'
        context['account'] = None
        context['date_from'] = getattr(self, 'date_from', '')
        context['date_to'] = getattr(self, 'date_to', '')
        context['date_error'] = getattr(self, 'date_error', '')
        context['instrument_filter'] = getattr(self, 'instrument_filter', '')
        context['kind_filter'] = getattr(self, 'kind_filter', '')
        context['account_filter'] = getattr(self, 'account_filter', '')
        context['filter_accounts'] = self.request.user.trading_accounts.all().order_by('name')
        context['transaction_kinds'] = TradingTransaction.Kind.choices
        query = self.request.GET.copy()
        query.pop('page', None)
        context['pagination_query'] = query.urlencode()
        return context


class AllPositionsView(LoginRequiredMixin, ListView):
    """Positions courantes de l'utilisateur, regroupées par classe d'actif."""

    model = Position
    template_name = 'trading_accounts/position_list.html'
    context_object_name = 'positions'

    def get_queryset(self):
        return Position.objects.filter(
            portfolio__account__user=self.request.user
        ).select_related('portfolio', 'portfolio__account')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        groups = {'cash': [], 'stock': [], 'forex': [], 'crypto': []}
        portfolio = getattr(self, 'portfolio', None)
        if portfolio is not None:
            accounts = [portfolio.account]
        else:
            accounts = list(
                self.request.user.trading_accounts.all().order_by('name')
            )
        for account in accounts:
            portfolio_balances = account.portfolios.exclude(cash_balances={})
            if portfolio is not None:
                portfolio_balances = portfolio_balances.filter(pk=portfolio.pk)
            for broker_portfolio in portfolio_balances:
                for currency, balance in (broker_portfolio.cash_balances or {}).items():
                    groups['cash'].append({
                        'account': account,
                        'portfolio': broker_portfolio,
                        'currency': currency,
                        'amount': balance.get('total'),
                        'snapshot_at': broker_portfolio.last_sync_at,
                    })
            if not portfolio_balances.exists():
                for currency, balance in (account.cash_balances or {}).items():
                    groups['cash'].append({
                        'account': account,
                        'portfolio': None,
                        'currency': currency,
                        'amount': balance.get('total'),
                        'snapshot_at': account.portfolio_snapshot_at,
                    })
        for position in context['positions']:
            text = f'{position.name} {position.ticker} {position.market}'.lower()
            if any(word in text for word in ('bitcoin', 'ethereum', 'crypto', 'btc', 'eth')):
                groups['crypto'].append(position)
            elif '/' in position.ticker or any(word in text for word in ('forex', 'currency pair')):
                groups['forex'].append(position)
            else:
                groups['stock'].append(position)
        display_groups = {'cash': [], 'stock': [], 'forex': [], 'crypto': []}
        capabilities_cache: dict = {}
        for key, items in groups.items():
            for item in items:
                account = item['account'] if key == 'cash' else item.account
                if account.platform not in capabilities_cache:
                    capabilities_cache[account.platform] = _platform_capabilities(
                        account.platform
                    )
                capabilities = capabilities_cache[account.platform]
                decimals = capabilities.currency_decimal_places
                quantum = Decimal(1).scaleb(-decimals)

                def money(value, quantum=quantum, decimals=decimals):
                    if value is None:
                        return '—'
                    rounded = Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)
                    return f'{rounded:.{decimals}f}'

                if key == 'cash':
                    item['amount_display'] = money(item['amount'])
                else:
                    item.quantity_display = (
                        f'{item.quantity.quantize(Decimal(1), rounding=ROUND_HALF_UP):.0f}'
                        if not capabilities.fractional_positions else str(item.quantity)
                    )
                    item.current_price_display = money(item.current_price)
                    item.market_value_display = money(item.market_value)
                    item.unrealized_pl_display = money(item.unrealized_pl)
                display_groups[key].append(item)
        context['position_groups'] = display_groups
        return context


class PortfolioPositionsView(AllPositionsView):
    """Positions courantes d'un portefeuille de l'utilisateur."""

    def get_queryset(self):
        portfolio = get_object_or_404(
            TradingPortfolio.objects.select_related('account'),
            pk=self.kwargs['portfolio_pk'],
            account__user=self.request.user,
        )
        self.portfolio = portfolio
        return Position.objects.filter(portfolio=portfolio).select_related(
            'portfolio', 'portfolio__account'
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['portfolio'] = self.portfolio
        context['account'] = self.portfolio.account
        context['page_title'] = f"Positions — {self.portfolio.name}"
        return context


class CurrencyChartsView(LoginRequiredMixin, View):
    """Graphiques de répartition des positions par devise."""

    template_name = 'trading_accounts/currency_charts.html'

    def get(self, request, *args, **kwargs):
        from collections import defaultdict
        from decimal import Decimal

        positions = Position.objects.filter(portfolio__account__user=request.user)
        grouped = defaultdict(lambda: {'count': 0, 'reported_value': Decimal(0), 'valued_count': 0})
        for position in positions:
            currency = (position.currency or 'Inconnue').upper()
            grouped[currency]['count'] += 1
            if position.market_value is not None:
                grouped[currency]['reported_value'] += position.market_value
                grouped[currency]['valued_count'] += 1

        data = [
            {'currency': currency, **values, 'reported_value': float(values['reported_value'])}
            for currency, values in sorted(grouped.items())
        ]
        return render(request, self.template_name, {'currency_data': data})


class PortfolioTransactionsView(AllTransactionsView):
    """Historique des transactions d'un portefeuille de l'utilisateur."""

    def get_queryset(self):
        portfolio = get_object_or_404(
            TradingPortfolio.objects.select_related('account'),
            pk=self.kwargs['portfolio_pk'],
            account__user=self.request.user,
        )
        self.portfolio = portfolio
        queryset = TradingTransaction.objects.filter(
            portfolio=portfolio
        ).select_related('portfolio', 'portfolio__account')
        queryset = self.annotate_instrument(queryset)
        queryset = self.filter_dates(queryset)
        self.instrument_filter = self.request.GET.get('instrument', '').strip()[:100]
        self.kind_filter = self.request.GET.get('kind', '').strip()
        valid_kinds = {choice[0] for choice in TradingTransaction.Kind.choices}
        if self.instrument_filter:
            queryset = queryset.filter(
                Q(broker_instrument_id__icontains=self.instrument_filter)
                | Q(instrument_name__icontains=self.instrument_filter)
            )
        if self.kind_filter in valid_kinds:
            queryset = queryset.filter(kind=self.kind_filter)
        else:
            self.kind_filter = ''
        self.account_filter = ''
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['portfolio'] = self.portfolio
        context['account'] = self.portfolio.account
        context['page_title'] = f"Transactions — {self.portfolio.name}"
        return context


class PortfolioCashMovementsView(LoginRequiredMixin, ListView):
    """Historique des opérations de cash d'un portefeuille de l'utilisateur.

    Les ``CashMovementRecord`` ne portent pas d'identifiant d'instrument.
    Le connecteur Degiro documente que l'``id`` d'un mouvement de caisse
    correspond à l'ID de la transaction correspondante dans l'endpoint
    transactions ; on résout donc le nom d'instrument en cascade via
    ``TradingTransaction.broker_transaction_id`` puis ``BrokerInstrument``
    sur (platform, broker_instrument_id).
    """

    model = CashMovementRecord
    template_name = 'trading_accounts/cash_movement_list.html'
    context_object_name = 'cash_movements'
    paginate_by = 50
    login_url = 'login'

    def get_queryset(self):
        portfolio = get_object_or_404(
            TradingPortfolio.objects.select_related('account'),
            pk=self.kwargs['portfolio_pk'],
            account__user=self.request.user,
        )
        self.portfolio = portfolio
        queryset = CashMovementRecord.objects.filter(
            portfolio=portfolio
        ).select_related('portfolio', 'portfolio__account')
        queryset = self.annotate_instrument(queryset)
        queryset = self.filter_dates(queryset)
        self.instrument_filter = self.request.GET.get('instrument', '').strip()[:100]
        if self.instrument_filter:
            # Le filtre "instrument" matche le nom d'instrument résolu via la
            # transaction correspondante, avec repli sur la description du
            # mouvement (utile quand aucun instrument n'est résolvable).
            queryset = queryset.filter(
                Q(instrument_name__icontains=self.instrument_filter)
                | Q(description__icontains=self.instrument_filter)
            )
        return queryset

    def annotate_instrument(self, queryset):
        """Attacher le nom d'instrument résolu en cascade (LEFT JOIN logique).

        Chaîne : CashMovementRecord.broker_movement_id →
        TradingTransaction.broker_transaction_id (même portefeuille) →
        BrokerInstrument sur (platform, broker_instrument_id).
        L'annotation se fait en deux temps car les OuterRef d'une
        sous-requête imbriquée se résolvent contre la requête intermédiaire.
        """
        transaction_sub = TradingTransaction.objects.filter(
            portfolio=OuterRef('portfolio'),
            broker_transaction_id=OuterRef('broker_movement_id'),
        ).values('broker_instrument_id')[:1]
        queryset = queryset.annotate(linked_instrument_id=Subquery(transaction_sub))
        instrument = BrokerInstrument.objects.filter(
            platform=OuterRef('portfolio__account__platform'),
            broker_instrument_id=OuterRef('linked_instrument_id'),
        )
        return queryset.annotate(
            instrument_name=Subquery(instrument.values('name')[:1]),
        )

    def filter_dates(self, queryset):
        from datetime import date
        self.date_from = self.request.GET.get('date_from', '').strip()
        self.date_to = self.request.GET.get('date_to', '').strip()
        self.date_error = ''
        try:
            if self.date_from:
                date.fromisoformat(self.date_from)
                queryset = queryset.filter(timestamp__date__gte=self.date_from)
            if self.date_to:
                date.fromisoformat(self.date_to)
                queryset = queryset.filter(timestamp__date__lte=self.date_to)
            if self.date_from and self.date_to and self.date_from > self.date_to:
                self.date_error = 'La date de début doit précéder la date de fin.'
                return queryset.none()
        except ValueError:
            self.date_error = 'Format de date invalide.'
            return queryset.none()
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['portfolio'] = self.portfolio
        context['account'] = self.portfolio.account
        context['page_title'] = f"Opérations de cash — {self.portfolio.name}"
        context['date_from'] = getattr(self, 'date_from', '')
        context['date_to'] = getattr(self, 'date_to', '')
        context['date_error'] = getattr(self, 'date_error', '')
        context['instrument_filter'] = getattr(self, 'instrument_filter', '')
        query = self.request.GET.copy()
        query.pop('page', None)
        context['pagination_query'] = query.urlencode()
        return context


class PortfolioOrdersView(LoginRequiredMixin, ListView):
    """Ordres en cours d'un portefeuille de l'utilisateur.

    Seuls les ordres encore ouverts (``is_open=True``) sont affichés ; les
    ordres terminés (exécutés ou annulés) sont exclus.
    """

    model = BrokerOrder
    template_name = 'trading_accounts/order_list.html'
    context_object_name = 'orders'
    paginate_by = 50
    login_url = 'login'

    def get_queryset(self):
        portfolio = get_object_or_404(
            TradingPortfolio.objects.select_related('account'),
            pk=self.kwargs['portfolio_pk'],
            account__user=self.request.user,
        )
        self.portfolio = portfolio
        return BrokerOrder.objects.filter(
            portfolio=portfolio, is_open=True
        ).select_related('portfolio', 'portfolio__account')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['portfolio'] = self.portfolio
        context['account'] = self.portfolio.account
        context['page_title'] = f"Ordres en cours — {self.portfolio.name}"
        return context


class AccountTransactionsRedirectView(LoginRequiredMixin, View):
    """Redirect the old account-level URL to that account's first portfolio."""

    def get(self, request: HttpRequest, account_pk: int) -> HttpResponseBase:
        account = get_object_or_404(
            TradingAccount, pk=account_pk, user=request.user
        )
        portfolio = account.portfolios.filter(is_active=True).first()
        if portfolio is None:
            messages.error(
                request,
                "Aucun portefeuille découvert pour ce compte. "
                "Lancez la découverte des portefeuilles du broker.",
            )
            return redirect('trading_accounts:account_manage', pk=account_pk)
        return redirect(
            'trading_accounts:portfolio_transactions', portfolio_pk=portfolio.pk
        )


class TradingAccountCreateView(LoginRequiredMixin, CreateView):
    """Créer un nouveau compte de trading."""
    
    model = TradingAccount
    form_class = TradingAccountForm
    template_name = 'trading_accounts/account_form.html'
    login_url = 'login'
    success_url = reverse_lazy('trading_accounts:account_list')
    
    def get_form_kwargs(self):
        """Fournir l'utilisateur courant au formulaire avant sa validation."""
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs
    
    def form_valid(self, form):
        """Valider et afficher un message de succès."""
        form.instance.user = self.request.user
        try:
            form.instance.full_clean()
        except ValidationError as e:
            form.add_error(None, e.message)
            return self.form_invalid(form)
        
        messages.success(self.request, f"Compte '{form.instance.name}' créé avec succès!")
        return super().form_valid(form)


class TradingAccountDeleteView(LoginRequiredMixin, DeleteView):
    """Supprimer un compte de trading."""
    
    model = TradingAccount
    template_name = 'trading_accounts/account_confirm_delete.html'
    login_url = 'login'
    success_url = reverse_lazy('trading_accounts:account_list')
    
    def get_queryset(self):
        """Autoriser uniquement l'utilisateur propriétaire."""
        return TradingAccount.objects.filter(user=self.request.user)
    
    def delete(self, request, *args, **kwargs):
        """Afficher un message de confirmation."""
        account_name = self.get_object().name
        messages.success(request, f"Compte '{account_name}' supprimé avec succès!")
        return super().delete(request, *args, **kwargs)


class BrokerCredentialsForm(forms.Form):
    """Formulaire pour configurer les identifiants broker.

    Pour eToro, l'API utilise deux clés statiques : ``broker_username``
    stocke la clé API (``x-api-key``) et ``broker_password`` la clé
    utilisateur (``x-user-key``).
    """

    ETORO_ENVIRONMENTS = (
        ("real", "Compte réel"),
        ("demo", "Compte démo"),
    )

    broker_username = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Identifiant fourni par le broker',
        }),
        label='Identifiant broker',
    )
    
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Mot de passe broker'
        }),
        required=False,
        help_text="Laissez vide pour conserver le mot de passe actuel"
    )

    etoro_environment = forms.ChoiceField(
        choices=ETORO_ENVIRONMENTS,
        initial="real",
        required=False,
        widget=forms.RadioSelect,
        label="Environnement eToro",
    )
    
    def __init__(self, *args, **kwargs):
        self.instance = kwargs.pop('instance', None)
        super().__init__(*args, **kwargs)
        self.is_etoro = bool(self.instance and self.instance.platform == 'ETORO')
        if self.is_etoro:
            self.fields['broker_username'].label = 'Clé API eToro (x-api-key)'
            self.fields['broker_username'].help_text = (
                "Générée dans eToro → Paramètres → Trading → API Key Management"
            )
            self.fields['broker_username'].widget.attrs['placeholder'] = 'x-api-key'
            self.fields['password'].label = 'Clé utilisateur eToro (x-user-key)'
            self.fields['password'].widget = forms.PasswordInput(attrs={
                'class': 'form-control',
                'placeholder': 'x-user-key',
            })
            self.fields['password'].help_text = (
                "Laissez vide pour conserver la clé actuelle"
            )
            self.fields['password'].required = False
            if self.instance.session_token:
                self.fields['etoro_environment'].initial = (
                    'demo' if '"demo"' in self.instance.session_token else 'real'
                )
        if self.instance:
            self.fields['broker_username'].initial = self.instance.broker_username
    
    def save(self, commit=True):
        account = self.instance
        if account is None:
            raise ValueError("An account instance is required")
        account.broker_username = self.cleaned_data.get('broker_username', '').strip()
        password = self.cleaned_data.get('password')
        if password:
            account.broker_password = password
        if not account.broker_username or not account.broker_password:
            if self.is_etoro:
                raise ValidationError(
                    "La clé API et la clé utilisateur eToro sont obligatoires."
                )
            raise ValidationError("L'identifiant et le mot de passe du broker sont obligatoires.")
        if self.is_etoro:
            # eToro n'a pas de session broker : le champ session chiffré
            # stocke l'environnement choisi (réel ou démo).
            environment = self.cleaned_data.get('etoro_environment') or 'real'
            account.session_token = json.dumps({"environment": environment})
        if commit:
            account.save()
        return account


class BrokerAccountManageView(LoginRequiredMixin, View):
    """Page unique de gestion d'un compte broker.

    Regroupe les informations du compte, les identifiants broker (avec
    test de connexion), la découverte des portefeuilles et la
    synchronisation des transactions. Le POST est dispatché sur le champ
    caché ``action``.
    """

    def get_account(self, request: HttpRequest, pk: int) -> TradingAccount:
        return get_object_or_404(TradingAccount, pk=pk, user=request.user)

    def get(self, request: HttpRequest, pk: int) -> HttpResponseBase:
        account = self.get_account(request, pk)
        return _render_manage_page(request, account)

    def post(self, request: HttpRequest, pk: int) -> HttpResponseBase:
        account = self.get_account(request, pk)
        action = request.POST.get('action', '')
        handlers = {
            'save_account': self._save_account,
            'save_credentials': self._save_credentials,
            'test_connection': self._test_connection,
            'discover': self._discover,
            'sync_full': lambda req, acc: _enqueue_account_sync(
                req, acc, TradingAccountSyncJob.Kind.TRANSACTIONS_FULL
            ),
            'sync_incremental': lambda req, acc: _enqueue_account_sync(
                req, acc, TradingAccountSyncJob.Kind.TRANSACTIONS_INCREMENTAL
            ),
            'sync_orders': lambda req, acc: _enqueue_account_sync(
                req, acc, TradingAccountSyncJob.Kind.ORDER
            ),
            'sync_positions': lambda req, acc: _enqueue_account_sync(
                req, acc, TradingAccountSyncJob.Kind.POSITIONS
            ),
        }
        handler = handlers.get(action)
        if handler is None:
            messages.error(request, "Action inconnue.")
            return redirect('trading_accounts:account_manage', pk=pk)
        return handler(request, account)

    def _manage_url(self, pk: int, anchor: str = '') -> str:
        return f"{reverse('trading_accounts:account_manage', args=[pk])}{anchor}"

    def _save_account(
        self, request: HttpRequest, account: TradingAccount
    ) -> HttpResponseBase:
        form = TradingAccountForm(
            request.POST, instance=account, user=request.user
        )
        if form.is_valid():
            try:
                form.instance.full_clean()
            except ValidationError as error:
                form.add_error(None, error.message)
            else:
                form.save()
                messages.success(
                    request, f"Compte '{account.name}' modifié avec succès!"
                )
                return redirect(
                    'trading_accounts:account_manage', pk=account.pk
                )
        return _render_manage_page(request, account, account_form=form)

    def _save_credentials(
        self, request: HttpRequest, account: TradingAccount
    ) -> HttpResponseBase:
        form = BrokerCredentialsForm(request.POST, instance=account)
        if form.is_valid():
            try:
                form.save()
            except ValidationError as error:
                form.add_error(None, error.message)
            else:
                messages.success(
                    request, "Les identifiants du broker ont été enregistrés."
                )
                return redirect(
                    'trading_accounts:account_manage', pk=account.pk
                )
        return _render_manage_page(request, account, credentials_form=form)

    def _login_with_challenge(
        self, request: HttpRequest, account: TradingAccount
    ) -> LoginResult:
        """Tenter une connexion broker en réutilisant le challenge en session."""
        challenge_state = _pop_challenge_state(request, account)
        if account.platform == SupportedPlatform.BOURSE_DIRECT.code:
            # Bourse Direct n'a pas de client Degiro : la reprise de défi
            # passe par la découverte de portefeuilles, qui gère déjà
            # login_with_2fa et la réinjection des cookies BD.
            discovery = discover_boursedirect_portfolios(
                account,
                challenge_state=challenge_state,
                code=(
                    request.POST.get('totp_code', '').strip()
                    or request.POST.get('sms_code', '').strip()
                    or None
                ),
                method='totp',
            )
            if discovery.login_result is not None:
                return discovery.login_result
            if discovery.success:
                return LoginResult(success=True)
            return LoginResult(
                success=False,
                error_message=discovery.error_message
                or "Connexion à Bourse Direct impossible.",
            )
        return login_to_broker(
            account,
            account.broker_password,
            request.POST.get('totp_code', '').strip() or None,
            request.POST.get('captcha_solution', '').strip() or None,
            challenge_state,
            request.POST.get('sms_code', '').strip() or None,
            request.POST.get('in_app_approved') == '1',
        )

    def _test_connection(
        self, request: HttpRequest, account: TradingAccount
    ) -> HttpResponseBase:
        # Enregistrer d'abord d'éventuelles modifications du formulaire
        # d'identifiants, afin de tester les identifiants saisis.
        credentials_form = BrokerCredentialsForm(request.POST, instance=account)
        if credentials_form.is_valid():
            try:
                credentials_form.save()
            except ValidationError as error:
                credentials_form.add_error(None, error.message)

        if not account.has_credentials:
            messages.error(
                request,
                "Configurez d'abord les identifiants broker pour ce compte.",
            )
            return _render_manage_page(
                request, account, credentials_form=credentials_form
            )

        result = self._login_with_challenge(request, account)
        if result.success:
            messages.success(
                request, f"Connexion à {account.platform_name} réussie."
            )
            return redirect('trading_accounts:account_manage', pk=account.pk)
        if result.requires_2fa or result.requires_captcha:
            _store_challenge_state(request, account, result)
        return _render_manage_page(
            request,
            account,
            credentials_form=credentials_form,
            challenge=result,
            challenge_action='test_connection',
        )

    def _discover(
        self, request: HttpRequest, account: TradingAccount
    ) -> HttpResponseBase:
        if account.platform not in DISCOVERABLE_PLATFORMS:
            messages.error(
                request,
                "La découverte de portefeuilles n'est pas disponible pour ce broker.",
            )
            return redirect('trading_accounts:account_manage', pk=account.pk)
        if not account.has_credentials:
            messages.error(
                request,
                "Configurez d'abord les identifiants broker pour ce compte.",
            )
            return redirect('trading_accounts:account_manage', pk=account.pk)

        challenge_state = _pop_challenge_state(request, account)
        totp_code = request.POST.get('totp_code', '').strip()
        sms_code = request.POST.get('sms_code', '').strip()
        email_code = request.POST.get('email_code', '').strip()
        captcha_solution = request.POST.get('captcha_solution', '').strip()
        in_app_approved = request.POST.get('in_app_approved') == '1'

        if account.platform == SupportedPlatform.ETORO.code:
            result = discover_etoro_portfolios(account)
            if result.success:
                count = store_etoro_portfolios(account, result.portfolios or [])
                messages.success(request, f"{count} compte(s) eToro découvert(s).")
            else:
                messages.error(
                    request,
                    result.error_message or "Échec de la découverte des comptes eToro.",
                )
            return redirect(self._manage_url(account.pk, '#portfolios'))

        if account.platform == SupportedPlatform.BOURSE_DIRECT.code:
            method = 'email' if email_code else 'sms' if sms_code else 'totp'
            result = discover_boursedirect_portfolios(
                account,
                challenge_state=challenge_state,
                code=totp_code or sms_code or email_code or None,
                method=method,
            )
            if result.login_result and result.login_result.requires_2fa:
                _store_challenge_state(request, account, result.login_result)
                return _render_manage_page(
                    request,
                    account,
                    challenge=result.login_result,
                    challenge_action='discover',
                )
            if result.success:
                count = store_boursedirect_portfolios(account, result.portfolios or [])
                messages.success(request, f"{count} portefeuille(s) découvert(s).")
            else:
                messages.error(
                    request,
                    result.error_message or "Échec de la découverte des portefeuilles.",
                )
            return redirect(self._manage_url(account.pk, '#portfolios'))

        # DEGIRO (seule autre plateforme découvrable).
        result = discover_degiro_portfolios(
            account,
            totp_code=totp_code or None,
            captcha_solution=captcha_solution or None,
            challenge_state=challenge_state,
            sms_code=sms_code or None,
            in_app_approved=in_app_approved,
        )
        if result.login_result and (
            result.login_result.requires_2fa or result.login_result.requires_captcha
        ):
            _store_challenge_state(request, account, result.login_result)
            return _render_manage_page(
                request,
                account,
                challenge=result.login_result,
                challenge_action='discover',
            )
        if result.success:
            count = store_degiro_portfolios(account, result.portfolios or [])
            messages.success(request, f"{count} portefeuille(s) découvert(s).")
        else:
            messages.error(
                request,
                result.error_message or "Échec de la découverte des portefeuilles.",
            )
        return redirect(self._manage_url(account.pk, '#portfolios'))


class SyncJobProgressView(LoginRequiredMixin, View):
    """Progress page and broker challenge handler for one sync job."""

    def get_job(self, request, pk):
        return get_object_or_404(
            TradingAccountSyncJob.objects.select_related('account'),
            pk=pk,
            account__user=request.user,
        )

    def get(self, request: HttpRequest, pk: int) -> HttpResponseBase:
        job = self.get_job(request, pk)
        self.expire_challenge_if_needed(job)
        return render(request, 'trading_accounts/sync_progress.html', {
            'job': job,
            'status_url': reverse_lazy('trading_accounts:sync_job_status', args=[job.pk]),
            # Le retour depuis l'historique des jobs doit pointer vers la liste,
            # pas vers la page d'où le job a été lancé.
            'return_url': reverse_lazy('trading_accounts:sync_job_history'),
            'challenge_methods': [job.challenge_method] if job.challenge_method else [],
            'stages': [
                {'code': code, 'label': label}
                for code, label in TradingAccountSyncJob.Stage.choices
            ],
        })

    def post(self, request: HttpRequest, pk: int) -> HttpResponseBase:
        job = self.get_job(request, pk)
        if request.POST.get('cancel') == '1':
            job.status = TradingAccountSyncJob.Status.FAILED
            job.progress_message = "Synchronisation annulée."
            job.challenge_state = ''
            job.finished_at = timezone.now()
            job.save(update_fields=[
                'status', 'progress_message', 'finished_at', '_challenge_state', 'updated_at'
            ])
            return redirect(job.origin_url)
        self.expire_challenge_if_needed(job)
        if job.status != TradingAccountSyncJob.Status.AWAITING_AUTH:
            return redirect('trading_accounts:sync_job_detail', pk=job.pk)

        try:
            challenge_state = json.loads(job.challenge_state)
        except (InvalidToken, ValueError, TypeError, json.JSONDecodeError):
            challenge_state = None
        if not isinstance(challenge_state, dict):
            job.status = TradingAccountSyncJob.Status.FAILED
            job.error_message = "Le défi d’authentification a expiré. Relancez la synchronisation."
            job.finished_at = timezone.now()
            job.challenge_state = ""
            job.save(update_fields=[
                'status', 'error_message', 'finished_at', '_challenge_state', 'updated_at'
            ])
            return redirect('trading_accounts:sync_job_detail', pk=job.pk)

        if job.account.platform == SupportedPlatform.BOURSE_DIRECT.code:
            # Bourse Direct ne passe pas par login_to_broker (qui construit un
            # client Degiro) : le code saisi est stocké chiffré sur le job et
            # le worker le transmettra aux fonctions de synchro BD, qui
            # reprennent la session via login_with_2fa.
            code = (
                request.POST.get('totp_code', '').strip()
                or request.POST.get('sms_code', '').strip()
            )
            job.pending_auth_code = code
            job.status = TradingAccountSyncJob.Status.QUEUED
            job.progress_message = "Code enregistré; reprise de la synchronisation…"
            # challenge_state est CONSERVÉ : le worker en a besoin pour
            # reconstruire challenge_kwargs et reprendre via login_with_2fa.
            # Le clearing a lieu dans le worker après la reprise.
            job.auth_error = ''
            job.error_message = ''
            job.save(update_fields=[
                'status', 'progress_message',
                '_pending_auth_code', 'auth_error', 'error_message', 'updated_at',
            ])
            enqueue_sync_job(job.pk)
            return redirect('trading_accounts:sync_job_detail', pk=job.pk)

        result = login_to_broker(
            job.account,
            job.account.broker_password,
            request.POST.get('totp_code', '').strip() or None,
            request.POST.get('captcha_solution', '').strip() or None,
            challenge_state,
            request.POST.get('sms_code', '').strip() or None,
            request.POST.get('in_app_approved') == '1',
        )

        if result.success:
            job.status = TradingAccountSyncJob.Status.QUEUED
            job.progress_message = "Authentification validée; reprise de la synchronisation…"
            job.challenge_method = ''
            job.challenge_state = ''
            job.captcha_site_key = ''
            job.captcha_image_data = ''
            job.auth_error = ''
            job.error_message = ''
            job.save(update_fields=[
                'status', 'progress_message', 'challenge_method', '_challenge_state',
                'captcha_site_key', 'captcha_image_data', 'auth_error', 'error_message',
                'updated_at',
            ])
            enqueue_sync_job(job.pk)
            return redirect('trading_accounts:sync_job_detail', pk=job.pk)

        if result.requires_2fa or result.requires_captcha:
            job.status = TradingAccountSyncJob.Status.AWAITING_AUTH
            job.auth_error = result.error_message or "Validation requise."
            job.challenge_method = (
                'captcha' if result.requires_captcha
                else (result.two_factor_methods or [''])[0]
            )
            job.challenge_state = json.dumps(result.challenge_state or {})
            job.captcha_site_key = result.captcha_site_key or ''
            job.captcha_image_data = result.captcha_image_data or ''
            job.save(update_fields=[
                'status', 'auth_error', 'challenge_method', '_challenge_state',
                'captcha_site_key', 'captcha_image_data', 'updated_at',
            ])
            return redirect('trading_accounts:sync_job_detail', pk=job.pk)

        job.status = TradingAccountSyncJob.Status.FAILED
        job.progress_message = "L’authentification a échoué."
        job.error_message = result.error_message or "Impossible de se connecter au broker."
        job.finished_at = timezone.now()
        job.challenge_method = ''
        job.challenge_state = ''
        job.save(update_fields=[
            'status', 'progress_message', 'error_message', 'finished_at',
            'challenge_method', '_challenge_state', 'updated_at',
        ])
        return redirect('trading_accounts:sync_job_detail', pk=job.pk)

    @staticmethod
    def expire_challenge_if_needed(job):
        if (
            job.status == TradingAccountSyncJob.Status.AWAITING_AUTH
            and timezone.now() - job.updated_at > timedelta(minutes=10)
        ):
            job.status = TradingAccountSyncJob.Status.FAILED
            job.progress_message = "Le défi d’authentification a expiré."
            job.error_message = "Relancez la synchronisation pour obtenir un nouveau défi."
            job.challenge_state = ''
            job.finished_at = timezone.now()
            job.save(update_fields=[
                'status', 'progress_message', 'error_message', 'finished_at',
                '_challenge_state', 'updated_at',
            ])


class SyncJobHistoryView(LoginRequiredMixin, ListView):
    """Historique des jobs de synchronisation de tous les comptes."""

    model = TradingAccountSyncJob
    template_name = 'trading_accounts/sync_job_history.html'
    context_object_name = 'jobs'
    paginate_by = 50
    login_url = 'login'

    def get_queryset(self):
        queryset = TradingAccountSyncJob.objects.filter(
            account__user=self.request.user
        ).select_related('account')
        self.status_filter = self.request.GET.get('status', '').strip()
        self.account_filter = self.request.GET.get('account_id', '').strip()
        valid_statuses = {choice[0] for choice in TradingAccountSyncJob.Status.choices}
        if self.status_filter in valid_statuses:
            queryset = queryset.filter(status=self.status_filter)
        else:
            self.status_filter = ''
        if self.account_filter.isdigit():
            queryset = queryset.filter(account_id=self.account_filter)
        else:
            self.account_filter = ''
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = 'Historique des jobs de synchronisation'
        context['status_filter'] = getattr(self, 'status_filter', '')
        context['account_filter'] = getattr(self, 'account_filter', '')
        context['filter_accounts'] = self.request.user.trading_accounts.all().order_by('name')
        context['job_statuses'] = TradingAccountSyncJob.Status.choices
        query = self.request.GET.copy()
        query.pop('page', None)
        context['pagination_query'] = query.urlencode()
        return context


class SyncJobStatusView(LoginRequiredMixin, View):
    """JSON polling endpoint; never returns secrets or challenge answers."""

    def get(self, request: HttpRequest, pk: int) -> JsonResponse:
        job = get_object_or_404(
            TradingAccountSyncJob,
            pk=pk,
            account__user=request.user,
        )
        return JsonResponse({
            'status': job.status,
            'stage': job.stage,
            'progress_message': job.progress_message,
            'progress_percent': job.progress_percent,
            'error_message': job.error_message,
            'positions_synced': job.positions_synced,
            'transactions_synced': job.transactions_synced,
            'origin_url': job.origin_url,
        })


class BrokerTransactionSyncView(LoginRequiredMixin, View):
    """Synchroniser l'historique de transactions d'un compte."""

    full_sync = False

    def post(self, request: HttpRequest, pk: int) -> HttpResponseBase:
        account = get_object_or_404(
            TradingAccount,
            pk=pk,
            user=request.user,
        )
        kind = (
            TradingAccountSyncJob.Kind.TRANSACTIONS_FULL
            if self.full_sync
            else TradingAccountSyncJob.Kind.TRANSACTIONS_INCREMENTAL
        )
        return _enqueue_account_sync(request, account, kind)


class FullBrokerTransactionSyncView(BrokerTransactionSyncView):
    """Récupérer l'historique complet des transactions du compte."""

    full_sync = True
