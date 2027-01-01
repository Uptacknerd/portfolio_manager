from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html

from setup_platforms import SupportedPlatform

from .broker_service import sync_transactions
from .models import Position, TradingAccount


@admin.register(TradingAccount)
class TradingAccountAdmin(admin.ModelAdmin):
    """Admin pour les comptes de trading."""
    
    list_display = ('name', 'user', 'platform', 'is_active', 'has_session', 'last_sync_at', 'created_at')
    list_filter = ('platform', 'is_active', 'created_at', 'user')
    search_fields = ('name', 'user__username', 'platform')
    exclude = ('user',)
    readonly_fields = ('created_at', 'updated_at')

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == 'platform':
            kwargs['choices'] = [
                (platform.code, platform.display_name)
                for platform in SupportedPlatform.available()
            ]
        return super().formfield_for_choice_field(db_field, request, **kwargs)

    def get_list_display(self, request):
        """Ajouter les commandes de synchronisation dans chaque ligne admin."""
        base_columns = list(super().get_list_display(request))
        csrf_token = get_token(request)
        sync_url_name = (
            f"admin:{self.model._meta.app_label}_"
            f"{self.model._meta.model_name}_sync_transactions"
        )

        def transaction_sync_controls(account):
            supported = account.platform in (
                SupportedPlatform.DEGIRO.code,
                SupportedPlatform.ETORO.code,
            )
            # eToro s'authentifie par clés API : aucune session à valider.
            ready = account.has_credentials and (
                supported
                and (
                    account.platform == SupportedPlatform.ETORO.code
                    or account.has_valid_session
                )
            )
            disabled_attribute = "" if ready else "disabled"
            full_url = reverse(sync_url_name, args=(account.pk, "full"))
            incremental_url = reverse(sync_url_name, args=(account.pk, "incremental"))
            buttons = format_html(
                '<form method="post" action="{}" style="margin:0 0 5px">'
                '<input type="hidden" name="csrfmiddlewaretoken" value="{}">'
                '<button type="submit" class="button" {}>Complète</button>'
                '</form>'
                '<form method="post" action="{}" style="margin:0">'
                '<input type="hidden" name="csrfmiddlewaretoken" value="{}">'
                '<button type="submit" class="button" {}>Incrémentale</button>'
                '</form>',
                full_url,
                csrf_token,
                disabled_attribute,
                incremental_url,
                csrf_token,
                disabled_attribute,
            )
            if not account.has_valid_session:
                note = format_html('<small>Session broker requise</small>')
            elif not supported:
                note = format_html('<small>Transactions non prises en charge</small>')
            else:
                note = ""
            return format_html("{}{}", buttons, note)

        transaction_sync_controls.short_description = "Synchronisation transactions"
        transaction_sync_controls.__name__ = "transaction_sync_controls"
        return [*base_columns, transaction_sync_controls]

    def get_urls(self):
        custom_urls = [
            path(
                "<path:object_id>/sync-transactions/<str:mode>/",
                self.admin_site.admin_view(self.sync_transactions_view),
                name=(
                    f"{self.model._meta.app_label}_"
                    f"{self.model._meta.model_name}_sync_transactions"
                ),
            ),
        ]
        return custom_urls + super().get_urls()

    def sync_transactions_view(self, request, object_id, mode):
        """Exécuter une synchronisation depuis la liste des comptes admin."""
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        account = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.has_change_permission(request, account):
            raise PermissionDenied
        if mode not in {"full", "incremental"}:
            return HttpResponseNotAllowed(["POST"])

        if not account.has_valid_session:
            messages.error(request, "Session expirée. Reconnectez-vous au broker.")
        else:
            result = sync_transactions(account, full_sync=(mode == "full"))
            if result.success:
                messages.success(
                    request,
                    f"{result.transactions_synced} transaction(s) synchronisée(s).",
                )
            else:
                messages.error(
                    request,
                    result.error_message or "Échec de synchronisation",
                )
        return HttpResponseRedirect(
            reverse(
                f"admin:{self.model._meta.app_label}_"
                f"{self.model._meta.model_name}_changelist"
            )
        )

    def get_form(self, request, obj=None, **kwargs):
        """Assigner l'utilisateur à l'instance avant la validation du formulaire."""
        base_form = super().get_form(request, obj, **kwargs)

        class UserBoundForm(base_form):
            def __init__(self, *args, **form_kwargs):
                super().__init__(*args, **form_kwargs)
                self.instance.user = request.user

        return UserBoundForm
    
    fieldsets = (
        ('Compte', {
            'fields': ('name', 'platform', 'is_active')
        }),
        ('Dates', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(boolean=True, description='Session')
    def has_session(self, obj):
        return obj.has_valid_session
    
    def get_queryset(self, request):
        """Filtrer les comptes selon l'utilisateur."""
        qs = super().get_queryset(request)
        if not request.user.is_superuser:
            qs = qs.filter(user=request.user)
        return qs
    
    def save_model(self, request, obj, form, change):
        """Assigner l'utilisateur automatiquement."""
        obj.user = request.user
        obj.full_clean()  # Valider le modèle
        super().save_model(request, obj, form, change)


@admin.register(Position)
class PositionAdmin(admin.ModelAdmin):
    """Admin pour les positions."""
    
    list_display = ('name', 'portfolio', 'quantity', 'currency', 'market_value', 'last_updated')
    list_filter = ('portfolio__account__platform', 'currency', 'portfolio')
    search_fields = ('name', 'ticker', 'isin', 'portfolio__account__name', 'portfolio__name')
    readonly_fields = ('created_at', 'last_updated')
    
    fieldsets = (
        ('Position', {
            'fields': ('portfolio', 'broker_position_id', 'instrument_id')
        }),
        ('Instrument', {
            'fields': ('name', 'ticker', 'isin', 'market', 'currency')
        }),
        ('Valeurs', {
            'fields': ('quantity', 'current_price', 'market_value', 'average_cost')
        }),
        ('Performance', {
            'fields': ('unrealized_pl', 'unrealized_pl_percent', 'weight_percent'),
            'classes': ('collapse',)
        }),
        ('Métadonnées', {
            'fields': ('created_at', 'last_updated'),
            'classes': ('collapse',)
        }),
    )
