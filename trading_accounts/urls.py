from django.urls import path

from .views import (
    AccountTransactionsRedirectView,
    AllPositionsView,
    AllTransactionsView,
    BrokerAccountManageView,
    BrokerTransactionSyncView,
    CurrencyChartsView,
    FullBrokerTransactionSyncView,
    PortfolioCashMovementsView,
    PortfolioTransactionsView,
    SyncJobHistoryView,
    SyncJobProgressView,
    SyncJobStatusView,
    TradingAccountCreateView,
    TradingAccountDeleteView,
    TradingAccountListView,
)

app_name = 'trading_accounts'

urlpatterns = [
    path('charts/', CurrencyChartsView.as_view(), name='currency_charts'),
    path('positions/', AllPositionsView.as_view(), name='position_list'),
    path(
        'transactions/',
        AllTransactionsView.as_view(),
        name='transaction_list'
    ),
    path(
        'portfolios/<int:portfolio_pk>/transactions/',
        PortfolioTransactionsView.as_view(),
        name='portfolio_transactions'
    ),
    path(
        'portfolios/<int:portfolio_pk>/cash/',
        PortfolioCashMovementsView.as_view(),
        name='portfolio_cash_movements'
    ),
    path(
        'trading-accounts/<int:account_pk>/transactions/',
        AccountTransactionsRedirectView.as_view(),
        name='account_transactions',
    ),
    path(
        'broker-accounts/',
        TradingAccountListView.as_view(),
        name='account_list'
    ),
    path(
        'trading-accounts/create/',
        TradingAccountCreateView.as_view(),
        name='account_create'
    ),
    path(
        'trading-accounts/<int:pk>/manage/',
        BrokerAccountManageView.as_view(),
        name='account_manage'
    ),
    path(
        'trading-accounts/<int:pk>/delete/',
        TradingAccountDeleteView.as_view(),
        name='account_delete'
    ),
    path(
        'sync-jobs/',
        SyncJobHistoryView.as_view(),
        name='sync_job_history',
    ),
    path(
        'sync-jobs/<int:pk>/',
        SyncJobProgressView.as_view(),
        name='sync_job_detail',
    ),
    path(
        'sync-jobs/<int:pk>/status/',
        SyncJobStatusView.as_view(),
        name='sync_job_status',
    ),
    path(
        'trading-accounts/<int:pk>/transactions-sync/incremental/',
        BrokerTransactionSyncView.as_view(),
        name='broker_transaction_sync_incremental'
    ),
    path(
        'trading-accounts/<int:pk>/transactions-sync/full/',
        FullBrokerTransactionSyncView.as_view(),
        name='broker_transaction_sync_full'
    ),
]
