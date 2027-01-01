"""Tests for trading account models, forms, views, and broker services."""

import base64
import json
import os
import tempfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from cryptography.fernet import Fernet, InvalidToken
from degiro_api.exceptions import DegiroError, SessionExpiredError
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase, modify_settings
from django.urls import reverse
from django.utils import timezone

from setup_platforms import SupportedPlatform

from .admin import TradingAccountAdmin
from .broker_service import (
    LoginResult,
    PortfolioDiscoveryResult,
    SyncResult,
    TransactionSyncResult,
    _build_client,
    _persist_positions,
    _persist_transactions,
    discover_degiro_portfolios,
    login_to_broker,
    store_degiro_portfolios,
    sync_positions,
    sync_transactions,
)
from .encryption import (
    decrypt_from_keyring,
    decrypt_value,
    encrypt_for_keyring,
    encrypt_value,
    is_encrypted,
)
from .key_manager import (
    KeyFileError,
    get_django_secret_key,
    get_key_file_path,
    get_master_key,
    load_or_create_key_file,
)
from .models import (
    BrokerInstrument,
    CashMovementRecord,
    Position,
    TradingAccount,
    TradingAccountSyncJob,
    TradingPortfolio,
    TradingTransaction,
)
from .sync_jobs import _run_sync_job
from .views import TradingAccountForm

User = get_user_model()


class TradingAccountModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("alice", password="password")

    def make_account(self, *, name="Main", platform="DEGIRO", user=None):
        return TradingAccount.objects.create(
            user=user or self.user,
            name=name,
            platform=platform,
        )

    def test_platform_code_has_display_name(self):
        account = self.make_account()

        self.assertEqual(account.platform_name, "Degiro")
        self.assertEqual(str(account), "Main (Degiro)")

    def test_unknown_legacy_platform_code_falls_back_to_code(self):
        account = self.make_account(platform="LEGACY")

        self.assertEqual(account.platform_name, "LEGACY")

    def test_user_is_required(self):
        account = TradingAccount(name="No owner", platform="DEGIRO")

        with self.assertRaises(ValidationError):
            account.full_clean()

    def test_account_name_is_unique_per_user_and_platform(self):
        self.make_account()
        duplicate = TradingAccount(user=self.user, name="Main", platform="DEGIRO")

        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_same_account_name_is_allowed_for_different_user(self):
        account = self.make_account()
        other_user = User.objects.create_user("bob", password="password")

        other_account = self.make_account(user=other_user)

        self.assertNotEqual(account.user_id, other_account.user_id)

    def test_database_enforces_account_uniqueness(self):
        self.make_account()

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_account()

    def test_delete_user_cascades_to_accounts(self):
        account = self.make_account()
        account_id = account.pk

        self.user.delete()

        self.assertFalse(TradingAccount.objects.filter(pk=account_id).exists())

    def test_password_and_session_token_are_encrypted_in_database(self):
        account = self.make_account()
        account.broker_password = "broker-password"
        account.session_token = '{"session_id":"secret"}'
        account.save()
        account.refresh_from_db()

        self.assertTrue(is_encrypted(account._broker_password))
        self.assertTrue(is_encrypted(account._session_token))
        self.assertEqual(account.broker_password, "broker-password")
        self.assertEqual(account.session_token, '{"session_id":"secret"}')

    def test_legacy_plaintext_credentials_remain_readable(self):
        account = self.make_account()
        account._broker_password = "legacy-password"
        account._session_token = "legacy-session"
        account.save()

        self.assertEqual(account.broker_password, "legacy-password")
        self.assertEqual(account.session_token, "legacy-session")

    def test_empty_credential_values_clear_encrypted_fields(self):
        account = self.make_account()
        account.broker_password = "secret"
        account.session_token = "session"
        account.save()
        account.broker_password = ""
        account.session_token = ""
        account.save()

        self.assertEqual(account._broker_password, "")
        self.assertEqual(account._session_token, "")
        self.assertFalse(account.has_credentials)

    def test_credentials_require_username_and_password(self):
        account = self.make_account()
        account.broker_password = "secret"
        account.save()
        self.assertFalse(account.has_credentials)

        account.broker_username = "alice@example.com"
        account.save()
        self.assertTrue(account.has_credentials)

    def test_session_validity_without_expiry_and_with_expiry(self):
        account = self.make_account()
        self.assertFalse(account.has_valid_session)

        account.session_token = "session"
        account.save()
        self.assertTrue(account.has_valid_session)

        account.session_expires_at = timezone.now() - timedelta(seconds=1)
        account.save()
        self.assertFalse(account.has_valid_session)

        account.session_expires_at = timezone.now() + timedelta(hours=1)
        account.save()
        self.assertTrue(account.has_valid_session)


class TradingAccountFormTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("form-user", password="password")

    @patch(
        "trading_accounts.views.SupportedPlatform.available",
        return_value=(SupportedPlatform.DEGIRO,),
    )
    def test_form_only_exposes_available_platforms_and_safe_fields(self, _available):
        form = TradingAccountForm(user=self.user)

        self.assertEqual(set(form.fields), {"name", "platform", "is_active"})
        self.assertNotIn("user", form.fields)
        self.assertEqual(
            list(form.fields["platform"].choices),
            [("DEGIRO", "Degiro")],
        )

    @patch(
        "trading_accounts.views.SupportedPlatform.available",
        return_value=(SupportedPlatform.DEGIRO,),
    )
    def test_hidden_user_is_assigned_before_model_validation(self, _available):
        form = TradingAccountForm(
            data={"name": "Account", "platform": "DEGIRO", "is_active": "on"},
            user=self.user,
        )

        self.assertTrue(form.is_valid(), form.errors)
        account = form.save()
        self.assertEqual(account.user, self.user)


class PositionModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("positions", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )

    def test_position_stores_instrument_values(self):
        position = Position.objects.create(
            portfolio=self.portfolio,
            broker_position_id="p-10",
            instrument_id="10",
            name="Example Corp",
            ticker="EXM",
            currency="EUR",
            quantity=Decimal("4.5"),
            current_price=Decimal("20.25"),
            market_value=Decimal("91.13"),
        )

        self.assertEqual(position.quantity, Decimal("4.50000000"))
        self.assertIn("Example Corp", str(position))

    def test_broker_position_id_is_unique_per_portfolio(self):
        Position.objects.create(
            portfolio=self.portfolio,
            broker_position_id="p-10",
            name="One",
            quantity=1,
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            Position.objects.create(
                portfolio=self.portfolio,
                broker_position_id="p-10",
                name="Duplicate",
                quantity=2,
            )

    def test_deleting_account_cascades_to_positions(self):
        Position.objects.create(
            portfolio=self.portfolio,
            broker_position_id="p-10",
            name="One",
            quantity=1,
        )

        self.account.delete()

        self.assertEqual(Position.objects.count(), 0)


class TradingTransactionModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("transactions", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )

    def make_transaction(self, **overrides):
        values = {
            "portfolio": self.portfolio,
            "timestamp": timezone.now(),
            "broker_transaction_id": "tx-100",
            "broker_instrument_id": "instrument-5",
            "side": TradingTransaction.Side.BUY,
            "quantity": Decimal("2.5"),
            "price": Decimal("12.34"),
            "currency": "EUR",
            "currency_exchange_fee": Decimal("0.15"),
            "exchange_rate": Decimal("1.0845000000"),
            "broker_transaction_fee": Decimal("1.00"),
            "broker_transaction_fee_currency": "EUR",
        }
        values.update(overrides)
        return TradingTransaction.objects.create(**values)

    def test_transaction_stores_requested_fields(self):
        transaction_record = self.make_transaction()

        self.assertEqual(transaction_record.portfolio, self.portfolio)
        self.assertEqual(transaction_record.account, self.account)
        self.assertEqual(transaction_record.broker_instrument_id, "instrument-5")
        self.assertEqual(transaction_record.quantity, Decimal("2.50000000"))
        self.assertEqual(transaction_record.price, Decimal("12.34000000"))
        self.assertEqual(transaction_record.currency, "EUR")
        self.assertEqual(transaction_record.currency_exchange_fee, Decimal("0.15000000"))
        self.assertEqual(transaction_record.broker_transaction_fee_currency, "EUR")
        self.assertEqual(transaction_record.get_side_display(), "Achat")

    def test_broker_transaction_id_is_unique_per_portfolio(self):
        self.make_transaction()

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_transaction()

    def test_same_broker_id_is_allowed_on_different_portfolios(self):
        other = TradingAccount.objects.create(
            user=self.user,
            name="Second",
            platform="DEGIRO",
        )
        other_portfolio = TradingPortfolio.objects.create(
            account=other, broker_portfolio_id="456", name="Compte 456"
        )
        self.make_transaction()

        other_transaction = self.make_transaction(
            portfolio=other_portfolio
        )

        self.assertEqual(other_transaction.broker_transaction_id, "tx-100")

    def test_missing_broker_ids_do_not_conflict(self):
        first = self.make_transaction(broker_transaction_id=None)
        second = self.make_transaction(broker_transaction_id=None)

        self.assertNotEqual(first.pk, second.pk)

    def test_transaction_is_deleted_with_account(self):
        self.make_transaction()

        self.account.delete()

        self.assertEqual(TradingTransaction.objects.count(), 0)


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class TradingAccountViewsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("view-user", password="password")
        self.other_user = User.objects.create_user("other-view", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Primary",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )
        self.client.force_login(self.user)

    def test_account_list_served_on_broker_accounts_url_with_new_title(self):
        response = self.client.get("/broker-accounts/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Comptes de courtiers")
        self.assertContains(response, self.account.name)

    def test_account_list_requires_login(self):
        self.client.logout()

        response = self.client.get(reverse("trading_accounts:account_list"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('trading_accounts:account_list')}",
        )

    def test_account_list_only_contains_current_users_accounts(self):
        other_account = TradingAccount.objects.create(
            user=self.other_user,
            name="Private account",
            platform="DEGIRO",
        )

        response = self.client.get(reverse("trading_accounts:account_list"))

        self.assertContains(response, self.account.name)
        self.assertNotContains(response, other_account.name)
        self.assertContains(response, "Connecté en tant que")
        self.assertContains(response, self.user.username)
        self.assertContains(response, "Se déconnecter")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, reverse("trading_accounts:transaction_list"))
        self.assertContains(
            response,
            reverse(
                "trading_accounts:portfolio_transactions",
                args=[self.portfolio.pk],
            ),
        )
        self.assertContains(response, "Synchronisation complète")
        self.assertContains(response, "Synchronisation incrémentale")
        self.assertContains(response, 'disabled')

    @patch(
        "trading_accounts.views.SupportedPlatform.available",
        return_value=(SupportedPlatform.DEGIRO,),
    )
    def test_create_account_uses_logged_in_user_and_hides_user_control(self, _available):
        response = self.client.get(reverse("trading_accounts:account_create"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="user"')

        response = self.client.post(
            reverse("trading_accounts:account_create"),
            {"name": "New account", "platform": "DEGIRO", "is_active": "on"},
        )

        self.assertRedirects(response, reverse("trading_accounts:account_list"))
        account = TradingAccount.objects.get(name="New account")
        self.assertEqual(account.user, self.user)

    @patch(
        "trading_accounts.views.SupportedPlatform.available",
        return_value=(SupportedPlatform.DEGIRO,),
    )
    def test_create_account_rejects_platform_without_connector(self, _available):
        with patch(
            "trading_accounts.views.SupportedPlatform.available",
            return_value=(),
        ):
            response = self.client.post(
                reverse("trading_accounts:account_create"),
                {"name": "Unsupported", "platform": "DEGIRO", "is_active": "on"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(TradingAccount.objects.filter(name="Unsupported").exists())

    @patch(
        "trading_accounts.views.SupportedPlatform.available",
        return_value=(SupportedPlatform.DEGIRO,),
    )
    def test_create_account_requires_name_and_platform(self, _available):
        response = self.client.post(
            reverse("trading_accounts:account_create"),
            {"name": "", "platform": "", "is_active": "on"},
        )

        self.assertEqual(response.status_code, 200)
        errors = response.context["form"].errors.as_data()
        self.assertEqual(errors["name"][0].code, "required")
        self.assertEqual(errors["platform"][0].code, "required")

    @patch(
        "trading_accounts.views.SupportedPlatform.available",
        return_value=(SupportedPlatform.DEGIRO,),
    )
    def test_update_account_keeps_current_user(self, _available):
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "save_account", "name": "Renamed", "platform": "DEGIRO", "is_active": "on"},
        )

        self.assertRedirects(
            response, reverse("trading_accounts:account_manage", args=[self.account.pk])
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.name, "Renamed")
        self.assertEqual(self.account.user, self.user)

    def test_owner_cannot_open_another_users_account(self):
        private_account = TradingAccount.objects.create(
            user=self.other_user,
            name="Private",
            platform="DEGIRO",
        )

        response = self.client.get(
            reverse("trading_accounts:account_manage", args=[private_account.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_delete_account_removes_account_and_related_records(self):
        transaction_record = TradingTransaction.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now(),
            broker_transaction_id="tx-delete",
            quantity=1,
            price=10,
            currency="EUR",
        )

        response = self.client.post(
            reverse("trading_accounts:account_delete", args=[self.account.pk])
        )

        self.assertRedirects(response, reverse("trading_accounts:account_list"))
        self.assertFalse(TradingAccount.objects.filter(pk=self.account.pk).exists())
        self.assertFalse(TradingTransaction.objects.filter(pk=transaction_record.pk).exists())

    def test_delete_account_confirmation_requires_login(self):
        self.client.logout()

        response = self.client.get(
            reverse("trading_accounts:account_delete", args=[self.account.pk])
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class TransactionHistoryViewsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("history-user", password="password")
        self.other_user = User.objects.create_user("history-other", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Main account",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )
        self.second_account = TradingAccount.objects.create(
            user=self.user,
            name="Second account",
            platform="BOURSE_DIRECT",
        )
        self.second_portfolio = TradingPortfolio.objects.create(
            account=self.second_account, broker_portfolio_id="456", name="Compte 456"
        )
        self.other_account = TradingAccount.objects.create(
            user=self.other_user,
            name="Other account",
            platform="DEGIRO",
        )
        self.other_portfolio = TradingPortfolio.objects.create(
            account=self.other_account, broker_portfolio_id="789", name="Compte 789"
        )
        self.client.force_login(self.user)

    def make_transaction(self, portfolio, broker_id):
        return TradingTransaction.objects.create(
            portfolio=portfolio,
            timestamp=timezone.now(),
            broker_transaction_id=broker_id,
            broker_instrument_id="instrument-1",
            side=TradingTransaction.Side.BUY,
            quantity=Decimal(1),
            price=Decimal(10),
            currency="EUR",
        )

    def test_global_history_shows_transactions_across_own_accounts(self):
        self.make_transaction(self.portfolio, "tx-own-1")
        self.make_transaction(self.second_portfolio, "tx-own-2")
        self.make_transaction(self.other_portfolio, "tx-private")

        response = self.client.get(reverse("trading_accounts:transaction_list"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "trading_accounts/transaction_list.html")
        self.assertContains(response, "tx-own-1")
        self.assertContains(response, "tx-own-2")
        self.assertNotContains(response, "tx-private")

    def test_per_account_history_is_scoped_to_account(self):
        self.make_transaction(self.portfolio, "tx-own")
        self.make_transaction(self.second_portfolio, "tx-second")

        response = self.client.get(
            reverse(
                "trading_accounts:portfolio_transactions",
                args=[self.portfolio.pk],
            ),
            follow=True,
        )

        self.assertContains(response, "tx-own")
        self.assertNotContains(response, "tx-second")
        self.assertContains(response, self.account.platform_name)

    def test_user_cannot_view_another_users_account_transactions(self):
        response = self.client.get(
            reverse("trading_accounts:account_transactions", args=[self.other_account.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_transaction_history_requires_login(self):
        self.client.logout()

        response = self.client.get(reverse("trading_accounts:transaction_list"))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_global_history_paginates_at_fifty_rows(self):
        for index in range(51):
            self.make_transaction(self.portfolio, f"tx-page-{index}")

        response = self.client.get(reverse("trading_accounts:transaction_list"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["transactions"]), 50)
        self.assertTrue(response.context["is_paginated"])

    def test_empty_history_has_helpful_message(self):
        response = self.client.get(reverse("trading_accounts:transaction_list"))

        self.assertContains(response, "Aucune transaction enregistrée")

    def test_history_displays_instrument_name_instead_of_broker_id(self):
        BrokerInstrument.objects.create(
            platform="DEGIRO",
            broker_instrument_id="instrument-1",
            name="FormFactor Inc",
            ticker="FORM",
        )
        self.make_transaction(self.portfolio, "tx-named")

        response = self.client.get(reverse("trading_accounts:transaction_list"))

        self.assertContains(response, "FormFactor Inc")
        self.assertNotContains(response, "instrument-1")

    def test_history_falls_back_to_broker_id_when_instrument_unknown(self):
        self.make_transaction(self.portfolio, "tx-unknown")

        response = self.client.get(reverse("trading_accounts:transaction_list"))

        self.assertContains(response, "instrument-1")

    def test_instrument_filter_matches_name_and_broker_id(self):
        BrokerInstrument.objects.create(
            platform="DEGIRO",
            broker_instrument_id="instrument-1",
            name="FormFactor Inc",
        )
        self.make_transaction(self.portfolio, "tx-filter")

        by_name = self.client.get(
            reverse("trading_accounts:transaction_list"), {"instrument": "formfactor"}
        )
        by_id = self.client.get(
            reverse("trading_accounts:transaction_list"), {"instrument": "instrument-1"}
        )

        self.assertEqual(len(by_name.context["transactions"]), 1)
        self.assertEqual(len(by_id.context["transactions"]), 1)


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class PortfolioCashMovementsViewTests(TestCase):
    """Tests for the per-portfolio cash movement history page."""

    def setUp(self):
        self.user = User.objects.create_user("cash-user", password="password")
        self.other_user = User.objects.create_user("cash-other", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Cash account",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )
        self.other_account = TradingAccount.objects.create(
            user=self.other_user,
            name="Other account",
            platform="DEGIRO",
        )
        self.other_portfolio = TradingPortfolio.objects.create(
            account=self.other_account, broker_portfolio_id="789", name="Compte 789"
        )
        self.client.force_login(self.user)

    def make_movement(self, portfolio, broker_id, **overrides):
        defaults = {
            "timestamp": timezone.now(),
            "kind": CashMovementRecord.Kind.DIVIDEND,
            "description": f"Dividend from broker {broker_id}",
            "currency": "EUR",
            "amount": Decimal("12.34"),
        }
        defaults.update(overrides)
        return CashMovementRecord.objects.create(
            portfolio=portfolio, broker_movement_id=broker_id, **defaults
        )

    def test_cash_page_lists_movements_with_kind_and_amount(self):
        self.make_movement(
            self.portfolio,
            "cash-1",
            kind=CashMovementRecord.Kind.DIVIDEND,
            amount=Decimal("12.34"),
        )
        self.make_movement(
            self.portfolio,
            "cash-2",
            kind=CashMovementRecord.Kind.CASHOUT,
            amount=Decimal("-500"),
        )

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "trading_accounts/cash_movement_list.html")
        self.assertContains(response, "Dividende")
        self.assertContains(response, "12,34000000")
        self.assertContains(response, "Cash-out")
        self.assertContains(response, "-500,00000000")

    def test_cash_page_is_scoped_to_the_portfolio(self):
        self.make_movement(self.portfolio, "cash-own")
        self.make_movement(self.other_portfolio, "cash-private")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk])
        )

        self.assertContains(response, "cash-own")
        self.assertNotContains(response, "cash-private")

    def test_cash_page_returns_404_for_another_users_portfolio(self):
        response = self.client.get(
            reverse(
                "trading_accounts:portfolio_cash_movements",
                args=[self.other_portfolio.pk],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_cash_page_requires_login(self):
        self.client.logout()

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk])
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_instrument_name_resolved_via_matching_transaction(self):
        BrokerInstrument.objects.create(
            platform="DEGIRO",
            broker_instrument_id="instrument-1",
            name="FormFactor Inc",
        )
        TradingTransaction.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now(),
            broker_transaction_id="tx-42",
            broker_instrument_id="instrument-1",
            side=TradingTransaction.Side.BUY,
            quantity=Decimal("1"),
            price=Decimal("10"),
            currency="EUR",
        )
        self.make_movement(
            self.portfolio, "tx-42", description="Dividend FormFactor"
        )

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk])
        )

        self.assertContains(response, "FormFactor Inc")

    def test_instrument_name_absent_when_no_matching_transaction(self):
        self.make_movement(self.portfolio, "cash-lonely", description="Deposit")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk])
        )

        self.assertNotContains(response, "FormFactor Inc")

    def test_instrument_filter_matches_resolved_name(self):
        BrokerInstrument.objects.create(
            platform="DEGIRO",
            broker_instrument_id="instrument-1",
            name="FormFactor Inc",
        )
        TradingTransaction.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now(),
            broker_transaction_id="tx-42",
            broker_instrument_id="instrument-1",
            side=TradingTransaction.Side.BUY,
            quantity=Decimal("1"),
            price=Decimal("10"),
            currency="EUR",
        )
        self.make_movement(
            self.portfolio, "tx-42", description="Dividend FormFactor"
        )
        self.make_movement(self.portfolio, "cash-other", description="Deposit")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk]),
            {"instrument": "formfactor"},
        )

        self.assertEqual(len(response.context["cash_movements"]), 1)
        self.assertEqual(response.context["cash_movements"][0].broker_movement_id, "tx-42")

    def test_instrument_filter_falls_back_to_description(self):
        self.make_movement(self.portfolio, "cash-a", description="Interest paid")
        self.make_movement(self.portfolio, "cash-b", description="Deposit")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk]),
            {"instrument": "interest"},
        )

        self.assertEqual(len(response.context["cash_movements"]), 1)
        self.assertEqual(response.context["cash_movements"][0].broker_movement_id, "cash-a")

    def test_date_filters_restrict_the_list(self):
        self.make_movement(
            self.portfolio,
            "cash-old",
            timestamp=timezone.now() - timedelta(days=400),
        )
        self.make_movement(self.portfolio, "cash-new")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk]),
            {"date_from": date.today().isoformat()},
        )

        self.assertEqual(len(response.context["cash_movements"]), 1)
        self.assertEqual(response.context["cash_movements"][0].broker_movement_id, "cash-new")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk]),
            {"date_to": (date.today() - timedelta(days=1)).isoformat()},
        )
        self.assertEqual(len(response.context["cash_movements"]), 1)
        self.assertEqual(response.context["cash_movements"][0].broker_movement_id, "cash-old")

    def test_invalid_date_shows_error_and_empty_list(self):
        self.make_movement(self.portfolio, "cash-1")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk]),
            {"date_from": "not-a-date"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Format de date invalide.")
        self.assertEqual(len(response.context["cash_movements"]), 0)

    def test_cash_page_paginates_at_fifty_rows(self):
        for index in range(51):
            self.make_movement(self.portfolio, f"cash-page-{index}")

        response = self.client.get(
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["paginator"].per_page, 50)
        self.assertEqual(len(response.context["cash_movements"]), 50)
        self.assertTrue(response.context["is_paginated"])

    def test_account_list_links_to_cash_page(self):
        response = self.client.get(reverse("trading_accounts:account_list"))

        self.assertContains(
            response,
            reverse("trading_accounts:portfolio_cash_movements", args=[self.portfolio.pk]),
        )
        self.assertContains(response, "Cash")


class TradingAccountAdminTests(TestCase):
    def setUp(self):
        self.site = admin.AdminSite()
        self.model_admin = TradingAccountAdmin(TradingAccount, self.site)
        self.request_factory = RequestFactory()
        self.user = User.objects.create_user(
            "staff-user",
            password="password",
            is_staff=True,
        )
        self.other_user = User.objects.create_user(
            "other-staff",
            password="password",
            is_staff=True,
        )

    def test_admin_form_hides_user_and_assigns_request_user_before_validation(self):
        request = self.request_factory.post("/admin/trading_accounts/tradingaccount/add/")
        request.user = self.user
        with patch.object(
            SupportedPlatform,
            "available",
            return_value=(SupportedPlatform.DEGIRO,),
        ):
            form_class = self.model_admin.get_form(request)
            form = form_class(
                data={"name": "Admin account", "platform": "DEGIRO", "is_active": "on"}
            )

        self.assertNotIn("user", form.fields)
        self.assertEqual(form.instance.user, self.user)
        self.assertTrue(form.is_valid(), form.errors)

    def test_admin_queryset_limits_regular_staff_to_their_accounts(self):
        own = TradingAccount.objects.create(
            user=self.user,
            name="Mine",
            platform="DEGIRO",
        )
        TradingAccount.objects.create(
            user=self.other_user,
            name="Other",
            platform="DEGIRO",
        )
        request = self.request_factory.get("/admin/trading_accounts/tradingaccount/")
        request.user = self.user

        self.assertEqual(list(self.model_admin.get_queryset(request)), [own])

    def test_admin_sets_request_user_on_save(self):
        request = self.request_factory.post("/admin/trading_accounts/tradingaccount/add/")
        request.user = self.user
        account = TradingAccount(name="Admin account", platform="DEGIRO")

        self.model_admin.save_model(request, account, form=None, change=False)

        self.assertEqual(account.user, self.user)

    def test_admin_account_form_hides_session_section(self):
        request = self.request_factory.get("/admin/trading_accounts/tradingaccount/")
        request.user = self.user

        fieldsets = self.model_admin.get_fieldsets(request)
        section_names = [name for name, _options in fieldsets]
        visible_fields = {
            field
            for _name, options in fieldsets
            for field in options["fields"]
        }

        self.assertNotIn("Session", section_names)
        self.assertNotIn("_session_token", visible_fields)
        self.assertNotIn("session_expires_at", visible_fields)

    def test_admin_changelist_shows_full_and_incremental_sync_buttons(self):
        account = TradingAccount.objects.create(
            user=self.user,
            name="Admin listed account",
            platform="DEGIRO",
        )
        superuser = User.objects.create_superuser(
            "sync-admin",
            email="sync-admin@example.com",
            password="password",
        )
        self.client.force_login(superuser)

        response = self.client.get(
            reverse("admin:trading_accounts_tradingaccount_changelist")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Synchronisation transactions")
        self.assertContains(response, "Complète")
        self.assertContains(response, "Incrémentale")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(
            response,
            reverse(
                "admin:trading_accounts_tradingaccount_sync_transactions",
                args=[account.pk, "full"],
            ),
        )

    @patch("trading_accounts.admin.sync_transactions")
    def test_admin_full_sync_button_runs_full_sync_and_returns_to_list(self, sync):
        account = TradingAccount.objects.create(
            user=self.user,
            name="Admin sync account",
            platform="DEGIRO",
        )
        account.session_token = '{"session_id":"active"}'
        account.save()
        superuser = User.objects.create_superuser(
            "sync-action-admin",
            email="sync-action-admin@example.com",
            password="password",
        )
        self.client.force_login(superuser)
        sync.return_value = TransactionSyncResult(success=True, transactions_synced=4)

        response = self.client.post(
            reverse(
                "admin:trading_accounts_tradingaccount_sync_transactions",
                args=[account.pk, "full"],
            )
        )

        self.assertRedirects(
            response,
            reverse("admin:trading_accounts_tradingaccount_changelist"),
        )
        sync.assert_called_once_with(account, full_sync=True)


class EncryptionTests(TestCase):
    def test_encrypt_decrypt_roundtrip_and_randomized_ciphertext(self):
        first = encrypt_value("secret")
        second = encrypt_value("secret")

        self.assertNotEqual(first, second)
        self.assertEqual(decrypt_value(first), "secret")
        self.assertEqual(decrypt_value(second), "secret")
        self.assertTrue(is_encrypted(first))

    def test_empty_values_are_not_encrypted_or_decrypted(self):
        self.assertFalse(is_encrypted(""))
        with self.assertRaises(ValueError):
            encrypt_value("")
        with self.assertRaises(ValueError):
            decrypt_value("")

    def test_plaintext_is_not_classified_as_encrypted(self):
        self.assertFalse(is_encrypted("plain-text"))

    def test_invalid_ciphertext_raises_invalid_token(self):
        with self.assertRaises(InvalidToken):
            decrypt_value("not-a-fernet-token")

    @patch.dict("os.environ", {"BROKER_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"x" * 32).decode()})
    def test_environment_encryption_key_is_used(self):
        ciphertext = encrypt_value("environment-key")
        key = base64.urlsafe_b64encode(b"x" * 32)

        self.assertEqual(Fernet(key).decrypt(ciphertext.encode()).decode(), "environment-key")

    @patch.dict("os.environ", {"BROKER_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"short").decode()})
    def test_invalid_environment_key_length_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "32 bytes"):
            encrypt_value("secret")

    def test_keyring_envelope_roundtrip(self):
        sealed = encrypt_for_keyring("session-cookie-data")
        self.assertTrue(is_encrypted(sealed))
        self.assertNotIn("session-cookie-data", sealed)
        self.assertEqual(decrypt_from_keyring(sealed), "session-cookie-data")

    def test_keyring_envelope_accepts_legacy_plaintext(self):
        self.assertEqual(decrypt_from_keyring("legacy-plaintext"), "legacy-plaintext")

    def test_keyring_envelope_rejects_empty_values(self):
        with self.assertRaises(ValueError):
            encrypt_for_keyring("")
        with self.assertRaises(ValueError):
            decrypt_from_keyring("")

    def test_ciphertext_from_other_key_is_rejected_without_fallback(self):
        # No legacy fallback: data encrypted with a different key (e.g. the
        # historical dev SECRET_KEY) must not be decryptable.
        other = Fernet(base64.urlsafe_b64encode(b"y" * 32))
        foreign = other.encrypt(b"foreign-secret").decode()
        with self.assertRaises(InvalidToken):
            decrypt_value(foreign)


class KeyManagerTests(TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.key_path = Path(self.tmpdir.name) / "secret.key"
        self.env_patch = patch.dict(
            "os.environ",
            {"PORTFOLIO_KEY_FILE": str(self.key_path)},
            clear=False,
        )
        self.env_patch.start()
        # Isolate from any host-provided keys.
        os.environ.pop("BROKER_ENCRYPTION_KEY", None)
        os.environ.pop("DJANGO_SECRET_KEY", None)

    def tearDown(self):
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_key_file_is_created_on_first_launch_with_restricted_permissions(self):
        master = load_or_create_key_file()

        self.assertEqual(len(master), 32)
        self.assertTrue(self.key_path.exists())
        if os.name != "nt":
            mode = self.key_path.stat().st_mode
            self.assertEqual(mode & 0o777, 0o600)

    def test_key_directory_is_restricted_to_owner(self):
        load_or_create_key_file()
        if os.name != "nt":
            mode = self.key_path.parent.stat().st_mode
            self.assertEqual(mode & 0o777, 0o700)

    def test_invalid_environment_key_raises_clean_error(self):
        with (patch.dict("os.environ", {"BROKER_ENCRYPTION_KEY": "not-base64!!"}),
              self.assertRaises(KeyFileError)):
            get_master_key()

    def test_key_file_is_reused_on_subsequent_launches(self):
        first = load_or_create_key_file()
        second = load_or_create_key_file()
        self.assertEqual(first, second)

    def test_generated_keys_are_random(self):
        first = load_or_create_key_file()
        self.key_path.unlink()
        second = load_or_create_key_file()
        self.assertNotEqual(first, second)

    def test_invalid_key_file_content_raises(self):
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        self.key_path.write_text("not-base64-!!!")
        with self.assertRaises(KeyFileError):
            load_or_create_key_file()

    def test_wrong_length_key_file_raises(self):
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        self.key_path.write_text(base64.urlsafe_b64encode(b"short").decode())
        with self.assertRaises(KeyFileError):
            load_or_create_key_file()

    def test_environment_key_takes_precedence_over_key_file(self):
        env_key = base64.urlsafe_b64encode(b"e" * 32).decode()
        with patch.dict("os.environ", {"BROKER_ENCRYPTION_KEY": env_key}):
            self.assertEqual(get_master_key(), b"e" * 32)
        # The key file must not have been created.
        self.assertFalse(self.key_path.exists())

    def test_encryption_uses_key_file_material(self):
        key = load_or_create_key_file()
        ciphertext = encrypt_value("from-key-file")
        fernet_key = base64.urlsafe_b64encode(key)
        self.assertEqual(Fernet(fernet_key).decrypt(ciphertext.encode()).decode(), "from-key-file")

    def test_django_secret_key_is_derived_and_stable(self):
        first = get_django_secret_key()
        second = get_django_secret_key()
        self.assertEqual(first, second)
        self.assertNotIn("django-insecure", first)
        # The raw master key must not leak into SECRET_KEY.
        self.assertNotIn(base64.urlsafe_b64encode(get_master_key()).decode(), first)

    def test_django_secret_key_env_override(self):
        with patch.dict("os.environ", {"DJANGO_SECRET_KEY": "explicit-signing-key"}):
            self.assertEqual(get_django_secret_key(), "explicit-signing-key")

    def test_key_file_path_override(self):
        self.assertEqual(get_key_file_path(), self.key_path)


class BrokerServiceTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user("broker-user", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro account",
            platform="DEGIRO",
            broker_username="broker@example.com",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )

    def test_position_sync_stores_calculated_unrealized_pl_not_raw_pl_base(self):
        position = SimpleNamespace(
            id="is3q",
            position_type="PRODUCT",
            size=15,
            price=78.26,
            value=1173.90,
            break_even_price=66.86,
            pl_base={"EUR": -1003.90},
            realized_product_pl=-1.0,
            realized_fx_pl=0.0,
            unrealized_pl_base=171.0,
            product=SimpleNamespace(name="iShares MSCI World Quality", symbol="IS3Q", isin=""),
        )
        _persist_positions(self.portfolio, [position])

        saved = Position.objects.get(
            portfolio=self.portfolio, broker_position_id="is3q"
        )
        self.assertEqual(saved.unrealized_pl, Decimal("171.000000"))

    def test_sync_requests_credentials_when_session_and_credentials_are_missing(self):
        result = sync_positions(self.account)

        self.assertFalse(result.success)
        self.assertIsNotNone(result.login_result)
        self.assertIn("identifiants", result.error_message)

    def test_sync_returns_error_for_invalid_session_payload(self):
        self.account.session_token = "not-json"
        self.account.save()

        result = sync_positions(self.account)

        self.assertFalse(result.success)
        self.assertIsNotNone(result.login_result)
        self.assertIn("identifiants", result.error_message)

    @patch("trading_accounts.broker_service.login_to_broker")
    @patch("trading_accounts.broker_service._fetch_broker_data", new_callable=AsyncMock)
    def test_rejected_session_triggers_login_then_retries_sync(self, fetch, login):
        self.account.broker_password = "broker-password"
        self.account.session_token = json.dumps({
            "int_account": "123", "session_id": "expired", "device_id": "device"
        })
        self.account.session_expires_at = timezone.now() - timedelta(hours=1)
        self.account.save()
        fetch.side_effect = [
            SessionExpiredError("expired"),
            ([], {}, None, {}),
            ([], {}, None, {}),
        ]

        def authenticate(account, password, *args, **kwargs):
            account.session_token = json.dumps({
                "int_account": "123", "session_id": "renewed", "device_id": "device"
            })
            account.session_expires_at = timezone.now() + timedelta(minutes=30)
            account.save()
            return LoginResult(success=True)

        login.side_effect = authenticate
        result = sync_positions(self.account, sync_ledger=False)

        self.assertTrue(result.success, result.error_message)
        self.assertEqual(fetch.await_count, 2)
        login.assert_called_once_with(
            self.account, "broker-password", None, None, None, None, False
        )

    @patch("trading_accounts.broker_service._build_client")
    def test_position_sync_updates_positions_without_fetching_transactions(self, build_client):
        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid", "device_id": "did"}
        )
        self.account.session_expires_at = timezone.now() + timedelta(minutes=10)
        self.account.save()
        old_position = Position.objects.create(
            portfolio=self.portfolio,
            broker_position_id="stale",
            name="Old holding",
            quantity=1,
        )
        position = SimpleNamespace(
            id="is3q",
            position_type="PRODUCT",
            size=3,
            price=Decimal("12.50"),
            value=Decimal("37.50"),
            break_even_price=Decimal("10.00"),
            unrealized_pl_base=Decimal("7.50"),
            product=SimpleNamespace(name="Example Corp", symbol="EXM", isin="US0000000001"),
        )
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_positions = AsyncMock(return_value=[position])
        client.get_cash = AsyncMock(
            return_value=SimpleNamespace(balances={}, as_of=None)
        )
        client.get_account_info = AsyncMock(
            return_value=SimpleNamespace(base_currency="EUR")
        )
        client.get_transactions = AsyncMock(return_value=[])
        client.get_cash_movements = AsyncMock(return_value=[])
        client.get_exchanges = AsyncMock(return_value={})
        build_client.return_value = client

        first_result = sync_positions(self.account)
        second_result = sync_positions(self.account)

        self.assertTrue(first_result.success, first_result.error_message)
        self.assertEqual(first_result.positions_synced, 1)
        self.assertTrue(second_result.success, second_result.error_message)
        self.assertFalse(Position.objects.filter(pk=old_position.pk).exists())
        self.assertEqual(Position.objects.filter(portfolio__account=self.account).count(), 1)
        client.get_positions.assert_awaited()
        self.assertFalse(TradingTransaction.objects.filter(portfolio__account=self.account).exists())
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.last_sync_at)

    @patch("trading_accounts.broker_service._build_client")
    def test_position_sync_populates_instrument_reference(self, build_client):
        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid", "device_id": "did"}
        )
        self.account.session_expires_at = timezone.now() + timedelta(minutes=10)
        self.account.save()
        position = SimpleNamespace(
            id="1140761",
            position_type="PRODUCT",
            size=3,
            price=Decimal("12.50"),
            value=Decimal("37.50"),
            break_even_price=Decimal("10.00"),
            unrealized_pl_base=Decimal("7.50"),
            product=SimpleNamespace(
                name="FormFactor Inc", symbol="FORM", isin="US3463751087",
                currency="USD", exchange_id="710",
            ),
        )
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_positions = AsyncMock(return_value=[position])
        client.get_cash = AsyncMock(
            return_value=SimpleNamespace(balances={}, as_of=None)
        )
        client.get_exchanges = AsyncMock(return_value={
            "710": SimpleNamespace(name="Euronext Paris", mic_code="XPAR", country="FR"),
        })
        build_client.return_value = client

        result = sync_positions(self.account, sync_ledger=False)

        self.assertTrue(result.success, result.error_message)
        instrument = BrokerInstrument.objects.get(
            platform="DEGIRO", broker_instrument_id="1140761"
        )
        self.assertEqual(instrument.name, "FormFactor Inc")
        self.assertEqual(instrument.ticker, "FORM")
        self.assertEqual(instrument.isin, "US3463751087")
        self.assertEqual(instrument.currency, "USD")
        self.assertEqual(instrument.market_name, "Euronext Paris")
        self.assertEqual(instrument.market_mic, "XPAR")
        self.assertEqual(instrument.market_country, "FR")

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_handles_broker_error(self, build_client):
        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid"}
        )
        self.account.save()
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_positions = AsyncMock(side_effect=DegiroError("unavailable"))
        build_client.return_value = client

        with patch("trading_accounts.broker_service.logger.exception"):
            result = sync_positions(self.account)

        self.assertFalse(result.success)
        self.assertIn("Erreur Degiro", result.error_message)

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_reports_network_errors_with_a_readable_message(self, build_client):
        """A network failure must not surface as an empty error message.

        httpx exceptions are not DegiroError; they used to escape to the
        worker, which stored an empty/uninformative error message.
        """
        import httpx

        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid"}
        )
        self.account.save()
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_positions = AsyncMock(
            side_effect=httpx.ReadTimeout("")
        )
        build_client.return_value = client

        with patch("trading_accounts.broker_service.logger.exception"):
            result = sync_positions(self.account)

        self.assertFalse(result.success)
        self.assertTrue(result.error_message and result.error_message.strip())
        self.assertIn("réseau", result.error_message)

    def test_build_client_restores_device_and_user_tokens(self):
        self.account.session_token = json.dumps(
            {"device_id": "device", "user_tokens": ["one", "two"]}
        )
        self.account.save()

        with patch("trading_accounts.broker_service.DegiroClient") as client_class:
            _build_client(self.account)

        client_class.assert_called_once_with(
            device_id="device",
            user_tokens=["one", "two"],
            timeout=60.0,
        )

    def test_invalid_transaction_date_is_skipped(self):
        transaction_record = SimpleNamespace(
            id=5,
            date="invalid-date",
        )

        _persist_transactions(self.portfolio, [transaction_record], "EUR")

        self.assertFalse(
            TradingTransaction.objects.filter(portfolio__account=self.account).exists()
        )

    def test_sync_without_discovered_portfolio_reports_error(self):
        account = TradingAccount.objects.create(
            user=self.user,
            name="No portfolio",
            platform="DEGIRO",
            broker_username="broker@example.com",
        )

        result = sync_positions(account)

        self.assertFalse(result.success)
        self.assertIn("découvert", result.error_message)
        self.assertFalse(account.portfolios.exists())

    @patch("trading_accounts.broker_service._build_client")
    def test_discover_degiro_portfolios_uses_stored_session(self, build_client):
        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid", "device_id": "did"}
        )
        self.account.session_expires_at = timezone.now() + timedelta(minutes=10)
        self.account.save()
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_portfolios = AsyncMock(
            return_value=[SimpleNamespace(int_account="123", base_currency="EUR")]
        )
        build_client.return_value = client

        result = discover_degiro_portfolios(self.account)

        self.assertTrue(result.success, result.error_message)
        self.assertEqual(len(result.portfolios), 1)
        client.get_portfolios.assert_awaited_once()

    @patch("trading_accounts.broker_service.login_to_broker")
    @patch("trading_accounts.broker_service._build_client")
    def test_discover_degiro_portfolios_logs_in_when_session_missing(self, build_client, login):
        self.account.broker_password = "broker-password"
        self.account.save()
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_portfolios = AsyncMock(
            return_value=[SimpleNamespace(int_account="123", base_currency=None)]
        )
        build_client.return_value = client

        def authenticate(account, password, *args, **kwargs):
            account.session_token = json.dumps(
                {"int_account": 123, "session_id": "sid", "device_id": "did"}
            )
            account.session_expires_at = timezone.now() + timedelta(minutes=30)
            account.save()
            return LoginResult(success=True)

        login.side_effect = authenticate

        result = discover_degiro_portfolios(self.account)

        self.assertTrue(result.success, result.error_message)
        login.assert_called_once_with(
            self.account, "broker-password", None, None, None, None, False
        )

    def test_store_degiro_portfolios_upserts_and_deactivates_stale(self):
        stale = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="999", name="Compte 999"
        )
        portfolios = [
            SimpleNamespace(int_account="123", base_currency="EUR"),
            SimpleNamespace(int_account="456", base_currency=None),
        ]

        count = store_degiro_portfolios(self.account, portfolios)

        self.assertEqual(count, 2)
        self.assertEqual(self.account.portfolios.filter(is_active=True).count(), 2)
        stale.refresh_from_db()
        self.assertFalse(stale.is_active)
        stored = self.account.portfolios.get(broker_portfolio_id="123")
        self.assertEqual(stored.name, "Compte 123 (EUR)")

    def test_store_degiro_portfolios_keeps_legacy_portfolio_with_data(self):
        legacy = TradingPortfolio.objects.create(
            account=self.account, name="Principal"
        )
        Position.objects.create(
            portfolio=legacy, broker_position_id="p-1", name="Holding", quantity=1
        )

        store_degiro_portfolios(
            self.account, [SimpleNamespace(int_account="123", base_currency="EUR")]
        )

        legacy.refresh_from_db()
        self.assertEqual(legacy.name, "Données historiques (avant découverte)")
        self.assertTrue(legacy.is_active)


class BrokerTransactionSyncTests(TransactionTestCase):
    """Transactions are persisted in batches so SQLite never holds a long write lock."""

    def setUp(self):
        self.user = User.objects.create_user("tx-sync", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro transactions",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )
        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid"}
        )
        self.account.session_expires_at = timezone.now() + timedelta(minutes=10)
        self.account.save()

    def make_transaction(self, transaction_id, date_text="2026-03-04T10:30:00+00:00"):
        return SimpleNamespace(
            id=transaction_id,
            date=date_text,
            product_id=42,
            product=SimpleNamespace(currency="USD"),
            is_buy=True,
            is_sell=False,
            quantity=3.0,
            price=12.5,
            auto_fx_fee_in_base_currency=0.25,
            fx_rate=0.92,
            fee_in_base_currency=1.5,
        )

    def make_client(self, transactions):
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_account_info = AsyncMock(
            return_value=SimpleNamespace(base_currency="EUR")
        )
        client.get_transactions = AsyncMock(return_value=transactions)
        client.get_cash_movements = AsyncMock(return_value=[])
        client.get_exchanges = AsyncMock(return_value={})
        return client

    @patch("trading_accounts.broker_service._build_client")
    def test_full_sync_requests_complete_period_and_upserts_all(self, build_client):
        transaction = self.make_transaction(7001)
        client = self.make_client([transaction])
        build_client.return_value = client

        result = sync_transactions(self.account, full_sync=True)
        repeated_result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        self.assertEqual(result.transactions_synced, 1)
        self.assertTrue(repeated_result.success)
        self.assertEqual(TradingTransaction.objects.filter(portfolio__account=self.account).count(), 1)
        call_kwargs = client.get_transactions.await_args.kwargs
        self.assertEqual(call_kwargs["from_date"], date(1970, 1, 1))
        self.assertEqual(call_kwargs["to_date"], timezone.localdate())
        self.assertTrue(call_kwargs["with_product_info"])
        saved = TradingTransaction.objects.get(portfolio__account=self.account)
        self.assertEqual(saved.broker_transaction_id, "7001")
        self.assertEqual(saved.side, TradingTransaction.Side.BUY)
        self.assertEqual(saved.currency, "USD")
        self.assertEqual(saved.currency_exchange_fee, Decimal("0.25000000"))
        self.assertEqual(saved.exchange_rate, Decimal("0.9200000000"))
        self.assertEqual(saved.broker_transaction_fee_currency, "EUR")

    @patch("trading_accounts.broker_service._build_client")
    def test_incremental_sync_starts_on_latest_known_transaction_date(self, build_client):
        known_timestamp = datetime(
            2026,
            3,
            4,
            8,
            0,
            tzinfo=UTC,
        )
        TradingTransaction.objects.create(
            portfolio=self.portfolio,
            timestamp=known_timestamp,
            broker_transaction_id="existing-transaction",
            quantity=1,
            price=10,
            currency="EUR",
        )
        client = self.make_client([
            self.make_transaction("existing-transaction"),
            self.make_transaction("new-transaction", "2026-03-04T12:30:00+00:00"),
        ])
        build_client.return_value = client

        result = sync_transactions(self.account, full_sync=False)

        self.assertTrue(result.success, result.error_message)
        self.assertEqual(result.transactions_synced, 2)
        self.assertEqual(TradingTransaction.objects.filter(portfolio__account=self.account).count(), 2)
        self.assertEqual(
            client.get_transactions.await_args.kwargs["from_date"],
            known_timestamp.date(),
        )

    @patch("trading_accounts.broker_service._build_client")
    def test_incremental_sync_without_known_transactions_starts_at_beginning(self, build_client):
        client = self.make_client([])
        build_client.return_value = client

        result = sync_transactions(self.account, full_sync=False)

        self.assertTrue(result.success)
        self.assertEqual(
            client.get_transactions.await_args.kwargs["from_date"],
            date(1970, 1, 1),
        )

    def test_sync_rejects_bourse_direct_until_connector_supports_transactions(self):
        self.account.platform = "BOURSE_DIRECT"
        self.account.save()

        result = sync_transactions(self.account, full_sync=True)

        self.assertFalse(result.success)
        self.assertIn("ne prend pas encore en charge", result.error_message)

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_commits_transactions_in_batches(self, build_client):
        """A full sync must not hold one long write transaction.

        SQLite serializes writers: a single huge transaction blocks the
        browser polling job status and surfaces "database is locked".
        Persistence must commit in bounded batches instead.
        """
        transactions = [
            self.make_transaction(7000 + index) for index in range(250)
        ]
        client = self.make_client(transactions)
        build_client.return_value = client

        with patch(
            "trading_accounts.broker_service.transaction.atomic",
            wraps=transaction.atomic,
        ) as atomic_spy:
            result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        self.assertEqual(result.transactions_synced, 250)
        # Count only the batches opened by the service, not Django internals.
        batch_opens = [
            call for call in atomic_spy.call_args_list
            if not call.args and not call.kwargs
        ]
        # One atomic block per batch, not one for the whole ledger.
        self.assertGreater(len(batch_opens), 1)
        self.assertLessEqual(len(batch_opens), 10)

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_reports_broker_errors(self, build_client):
        client = self.make_client([])
        client.get_account_info = AsyncMock(side_effect=DegiroError("unavailable"))
        build_client.return_value = client

        with patch("trading_accounts.broker_service.logger.exception"):
            result = sync_transactions(self.account, full_sync=False)

        self.assertFalse(result.success)
        self.assertIn("Erreur Degiro", result.error_message)

    @patch("trading_accounts.broker_service._build_client")
    def test_transaction_sync_reports_network_errors_with_a_readable_message(self, build_client):
        """A network failure during transaction sync must not be silent."""
        import httpx

        client = self.make_client([])
        client.get_account_info = AsyncMock(side_effect=httpx.ConnectError(""))
        build_client.return_value = client

        with patch("trading_accounts.broker_service.logger.exception"):
            result = sync_transactions(self.account, full_sync=False)

        self.assertFalse(result.success)
        self.assertTrue(result.error_message and result.error_message.strip())
        self.assertIn("réseau", result.error_message)


class BrokerCashMovementSyncTests(TransactionTestCase):
    """Cash movements (dividends, taxes, cash in/out) are stored separately."""

    def setUp(self):
        self.user = User.objects.create_user("cash-sync", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro cash",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )
        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid"}
        )
        self.account.session_expires_at = timezone.now() + timedelta(minutes=10)
        self.account.save()

    def make_movement(self, movement_id, description, change, currency="EUR",
                      movement_type="CASH_TRANSACTION", movement_date="2026-06-15T00:00:00"):
        return SimpleNamespace(
            id=movement_id,
            type=movement_type,
            currency=currency,
            date=movement_date,
            value_date=movement_date,
            description=description,
            change=change,
        )

    def make_client(self, movements, base_currency="EUR"):
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_account_info = AsyncMock(
            return_value=SimpleNamespace(
                base_currency=base_currency,
                convert_to_base=lambda amount, currency: (
                    amount if currency == base_currency else None
                ),
            )
        )
        client.get_cash_movements = AsyncMock(return_value=movements)
        client.get_transactions = AsyncMock(return_value=[])
        client.get_exchanges = AsyncMock(return_value={})
        return client

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_stores_dividend_tax_and_cash_movements(self, build_client):
        movements = [
            self.make_movement(1, "Dividende", 12.34),
            self.make_movement(2, "Impôts sur dividende", -3.21),
            self.make_movement(3, "Versement de fonds", 500.0),
            self.make_movement(4, "Retrait Flatex", -200.0),
            self.make_movement(5, "Virement", 10.0, movement_type="FLATEX_CASH_SWEEP"),
        ]
        build_client.return_value = self.make_client(movements)

        result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        records = CashMovementRecord.objects.filter(portfolio=self.portfolio)
        self.assertEqual(records.count(), 4)  # sweeps are excluded
        by_id = {r.broker_movement_id: r for r in records}
        self.assertEqual(by_id["1"].kind, CashMovementRecord.Kind.DIVIDEND)
        self.assertEqual(by_id["1"].amount, Decimal("12.34000000"))
        self.assertEqual(by_id["2"].kind, CashMovementRecord.Kind.DIVIDEND_TAX)
        self.assertEqual(by_id["2"].amount, Decimal("-3.21000000"))
        self.assertEqual(by_id["3"].kind, CashMovementRecord.Kind.CASHIN)
        self.assertEqual(by_id["4"].kind, CashMovementRecord.Kind.CASHOUT)
        self.assertEqual(by_id["1"].currency, "EUR")
        self.assertEqual(by_id["1"].amount_in_base, Decimal("12.34000000"))

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_is_idempotent_on_movement_id(self, build_client):
        movements = [self.make_movement(7, "Dividende", 5.0)]
        build_client.return_value = self.make_client(movements)

        sync_transactions(self.account, full_sync=True)
        sync_transactions(self.account, full_sync=True)

        self.assertEqual(
            CashMovementRecord.objects.filter(portfolio=self.portfolio).count(), 1
        )

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_converts_to_base_currency_when_rate_available(self, build_client):
        movements = [self.make_movement(9, "Dividend", 100.0, currency="USD")]
        client = self.make_client(movements)
        client.get_account_info.return_value = SimpleNamespace(
            base_currency="EUR",
            convert_to_base=lambda amount, currency: (
                amount / 1.1 if currency == "USD" else amount
            ),
        )
        build_client.return_value = client

        result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        record = CashMovementRecord.objects.get(portfolio=self.portfolio)
        self.assertEqual(record.currency, "USD")
        self.assertEqual(record.amount, Decimal("100.00000000"))
        self.assertEqual(record.amount_in_base, Decimal("90.90909091"))

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_leaves_amount_in_base_null_without_rate(self, build_client):
        movements = [self.make_movement(9, "Dividend", 100.0, currency="USD")]
        build_client.return_value = self.make_client(movements)

        result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        record = CashMovementRecord.objects.get(portfolio=self.portfolio)
        self.assertIsNone(record.amount_in_base)

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_requests_cash_movements_for_the_synced_period(self, build_client):
        build_client.return_value = self.make_client([])

        result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        call_kwargs = build_client.return_value.get_cash_movements.await_args.kwargs
        self.assertEqual(call_kwargs["from_date"], date(1970, 1, 1))
        self.assertEqual(call_kwargs["to_date"], timezone.localdate())

    @patch("trading_accounts.broker_service._build_client")
    def test_incremental_sync_resumes_from_latest_cash_movement(self, build_client):
        CashMovementRecord.objects.create(
            portfolio=self.portfolio,
            broker_movement_id="known-cash",
            timestamp=datetime(2026, 6, 15, 8, 0, tzinfo=UTC),
            kind=CashMovementRecord.Kind.DIVIDEND,
            currency="EUR",
            amount=Decimal("12.00"),
        )
        build_client.return_value = self.make_client([])

        result = sync_transactions(self.account, full_sync=False)

        self.assertTrue(result.success, result.error_message)
        call_kwargs = build_client.return_value.get_cash_movements.await_args.kwargs
        self.assertEqual(call_kwargs["from_date"], date(2026, 6, 15))

    @patch("trading_accounts.broker_service._build_client")
    def test_cash_movement_sync_failure_does_not_fail_transaction_sync(self, build_client):
        client = self.make_client([])
        client.get_cash_movements = AsyncMock(side_effect=DegiroError("boom"))
        build_client.return_value = client

        with patch("trading_accounts.broker_service.logger.exception"):
            result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)


class BrokerInstrumentSyncTests(TransactionTestCase):
    """Transactions populate a global broker-instrument reference table."""

    def setUp(self):
        self.user = User.objects.create_user("instrument-sync", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro instruments",
            platform="DEGIRO",
        )
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account, broker_portfolio_id="123", name="Compte 123"
        )
        self.account.session_token = json.dumps(
            {"int_account": 123, "session_id": "sid"}
        )
        self.account.session_expires_at = timezone.now() + timedelta(minutes=10)
        self.account.save()

    def make_transaction(self, transaction_id, product_id=42):
        return SimpleNamespace(
            id=transaction_id,
            date="2026-03-04T10:30:00+00:00",
            product_id=product_id,
            product=SimpleNamespace(
                name="FormFactor Inc",
                symbol="FORM",
                isin="US3463751087",
                currency="USD",
                exchange_id="710",
            ),
            is_buy=True,
            is_sell=False,
            quantity=3.0,
            price=12.5,
            auto_fx_fee_in_base_currency=0.0,
            fx_rate=1.0,
            fee_in_base_currency=0.0,
        )

    def make_client(self, transactions, exchanges=None):
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.set_session = MagicMock()
        client.get_account_info = AsyncMock(
            return_value=SimpleNamespace(base_currency="EUR")
        )
        client.get_transactions = AsyncMock(return_value=transactions)
        client.get_cash_movements = AsyncMock(return_value=[])
        client.get_exchanges = AsyncMock(return_value=exchanges or {})
        return client

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_stores_instrument_with_market_from_dictionary(self, build_client):
        exchanges = {
            "710": SimpleNamespace(
                name="Euronext Paris", mic_code="XPAR", country="FR"
            ),
        }
        build_client.return_value = self.make_client(
            [self.make_transaction(7001)], exchanges=exchanges
        )

        result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        instrument = BrokerInstrument.objects.get(
            platform="DEGIRO", broker_instrument_id="42"
        )
        self.assertEqual(instrument.name, "FormFactor Inc")
        self.assertEqual(instrument.ticker, "FORM")
        self.assertEqual(instrument.isin, "US3463751087")
        self.assertEqual(instrument.currency, "USD")
        self.assertEqual(instrument.market_name, "Euronext Paris")
        self.assertEqual(instrument.market_mic, "XPAR")
        self.assertEqual(instrument.market_country, "FR")

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_is_idempotent_and_updates_metadata(self, build_client):
        build_client.return_value = self.make_client([self.make_transaction(7001)])
        sync_transactions(self.account, full_sync=True)

        # A second sync with refreshed metadata updates the same row.
        transaction = self.make_transaction(7001)
        transaction.product.name = "FormFactor Inc (refreshed)"
        build_client.return_value = self.make_client([transaction])
        sync_transactions(self.account, full_sync=True)

        self.assertEqual(BrokerInstrument.objects.count(), 1)
        instrument = BrokerInstrument.objects.get(broker_instrument_id="42")
        self.assertEqual(instrument.name, "FormFactor Inc (refreshed)")

    @patch("trading_accounts.broker_service._build_client")
    def test_instruments_are_shared_across_platforms(self, build_client):
        build_client.return_value = self.make_client([self.make_transaction(7001)])
        sync_transactions(self.account, full_sync=True)

        etoro_account = TradingAccount.objects.create(
            user=self.user, name="eToro", platform="ETORO"
        )
        etoro_portfolio = TradingPortfolio.objects.create(
            account=etoro_account, broker_portfolio_id="E1", name="eToro 1"
        )
        etoro_account.session_token = json.dumps(
            {"int_account": "E1", "session_id": "sid"}
        )
        etoro_account.session_expires_at = timezone.now() + timedelta(minutes=10)
        etoro_account.save()

        # Same broker id on another platform must not collide.
        instrument = BrokerInstrument.objects.create(
            platform="ETORO",
            broker_instrument_id="42",
            name="Autre broker",
        )
        self.assertEqual(
            BrokerInstrument.objects.filter(
                broker_instrument_id="42"
            ).count(),
            2,
        )
        degiro_instrument = BrokerInstrument.objects.get(
            platform="DEGIRO", broker_instrument_id="42"
        )
        self.assertEqual(degiro_instrument.name, "FormFactor Inc")
        self.assertNotEqual(degiro_instrument.pk, instrument.pk)
        self.assertIsNotNone(etoro_portfolio)

    @patch("trading_accounts.broker_service._build_client")
    def test_exchange_dictionary_failure_is_best_effort(self, build_client):
        client = self.make_client([self.make_transaction(7001)])
        client.get_exchanges = AsyncMock(side_effect=DegiroError("boom"))
        build_client.return_value = client

        with patch("trading_accounts.broker_service.logger.exception"):
            result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        instrument = BrokerInstrument.objects.get(broker_instrument_id="42")
        self.assertEqual(instrument.name, "FormFactor Inc")
        self.assertEqual(instrument.market_name, "")

    @patch("trading_accounts.broker_service._build_client")
    def test_transaction_without_product_is_not_stored(self, build_client):
        transaction = self.make_transaction(7001)
        transaction.product = None
        build_client.return_value = self.make_client([transaction])

        result = sync_transactions(self.account, full_sync=True)

        self.assertTrue(result.success, result.error_message)
        self.assertEqual(BrokerInstrument.objects.count(), 0)

    @patch("trading_accounts.broker_service._build_client")
    def test_sync_reports_progress_for_every_stage(self, build_client):
        """Progress must cover cash movements and instruments, not only trades.

        Otherwise the UI bar sits at 100% while the remaining stages run and
        the user thinks the sync is stuck.
        """
        transaction = self.make_transaction(7001)
        transaction.product = SimpleNamespace(
            name="FormFactor Inc", symbol="FORM", isin="US3463751087",
            currency="USD", exchange_id="710",
        )
        movement = SimpleNamespace(
            id=1, type="CASH_TRANSACTION", currency="EUR",
            date="2026-06-15T00:00:00", value_date="2026-06-15T00:00:00",
            description="Dividende", change=12.34,
        )
        client = self.make_client([transaction])
        client.get_cash_movements = AsyncMock(return_value=[movement])
        build_client.return_value = client

        events = []
        sync_transactions(
            self.account,
            full_sync=True,
            progress_callback=lambda stage, percent, processed, total: events.append(stage),
        )

        # Consecutive callbacks may repeat a stage (per-transaction updates);
        # the stage sequence must cover every persistence step.
        self.assertEqual(
            list(dict.fromkeys(events)),
            [
                "download",
                "transactions",
                "cash_movements",
                "instruments",
            ],
        )


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class BrokerAccountManageViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("manage-user", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro",
            platform="DEGIRO",
            broker_username="broker@example.com",
        )
        self.client.force_login(self.user)

    def test_manage_page_renders_all_sections(self):
        response = self.client.get(
            reverse("trading_accounts:account_manage", args=[self.account.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Informations du compte")
        self.assertContains(response, "Identifiants broker")
        self.assertContains(response, "Portefeuilles découverts")
        self.assertContains(response, "Synchronisation")
        self.assertContains(response, "Tester la connexion")
        self.assertContains(response, "Découvrir les portefeuilles")
        self.assertContains(response, "Supprimer ce compte")
        self.assertNotContains(response, "_session_token")

    def test_manage_page_does_not_expose_other_users_account(self):
        other = User.objects.create_user("other-manage", password="password")
        account = TradingAccount.objects.create(
            user=other,
            name="Private",
            platform="DEGIRO",
            broker_username="private@example.com",
        )

        response = self.client.get(
            reverse("trading_accounts:account_manage", args=[account.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_save_account_action_updates_account(self):
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "save_account", "name": "Renamed", "platform": "DEGIRO", "is_active": "on"},
        )

        self.assertRedirects(
            response, reverse("trading_accounts:account_manage", args=[self.account.pk])
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.name, "Renamed")

    def test_save_credentials_action_stores_credentials(self):
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {
                "action": "save_credentials",
                "broker_username": "new@example.com",
                "password": "secret",
            },
        )

        self.assertRedirects(
            response, reverse("trading_accounts:account_manage", args=[self.account.pk])
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.broker_username, "new@example.com")
        self.assertTrue(self.account.broker_password)

    def test_unknown_action_redirects_back_to_manage_page(self):
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "not_a_real_action"},
        )

        self.assertRedirects(
            response, reverse("trading_accounts:account_manage", args=[self.account.pk])
        )

    @patch("trading_accounts.views.login_to_broker")
    def test_test_connection_success_shows_message(self, login):
        self.account.broker_password = "secret"
        self.account.save()
        login.return_value = LoginResult(success=True)

        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "test_connection"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "réussie")
        login.assert_called_once_with(
            self.account, "secret", None, None, None, None, False
        )

    @patch("trading_accounts.views.login_to_broker")
    def test_test_connection_renders_second_factor_challenge(self, login):
        self.account.broker_password = "secret"
        self.account.save()
        login.return_value = LoginResult(
            success=False,
            requires_2fa=True,
            two_factor_methods=["totp"],
            error_message="Code TOTP requis",
            challenge_state={"foo": "bar"},
        )

        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "test_connection"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Code TOTP requis")
        self.assertContains(response, 'name="totp_code"')
        self.assertTrue(response.context["challenge"].requires_2fa)
        self.assertEqual(response.context["challenge_action"], "test_connection")
        self.assertIn(
            f"broker_auth_challenge_{self.account.pk}", self.client.session
        )

    @patch("trading_accounts.views.login_to_broker")
    def test_test_connection_displays_broker_error(self, login):
        self.account.broker_password = "secret"
        self.account.save()
        login.return_value = LoginResult(
            success=False,
            error_message="Identifiants incorrects",
        )

        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "test_connection"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Identifiants incorrects")

    def test_test_connection_without_credentials_shows_error(self):
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "test_connection"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "abord les identifiants broker pour ce compte")

    @patch("trading_accounts.views.store_degiro_portfolios")
    @patch("trading_accounts.views.discover_degiro_portfolios")
    def test_discover_action_stores_discovered_portfolios(self, discover, store):
        self.account.broker_password = "secret"
        self.account.save()
        discover.return_value = PortfolioDiscoveryResult(
            success=True,
            portfolios=[SimpleNamespace(int_account="123", base_currency="EUR")],
        )
        store.return_value = 1

        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "discover"},
        )

        self.assertRedirects(
            response,
            f"{reverse('trading_accounts:account_manage', args=[self.account.pk])}#portfolios",
        )
        discover.assert_called_once_with(
            self.account,
            totp_code=None,
            captcha_solution=None,
            challenge_state=None,
            sms_code=None,
            in_app_approved=False,
        )
        store.assert_called_once_with(
            self.account, [SimpleNamespace(int_account="123", base_currency="EUR")]
        )

    @patch("trading_accounts.views.discover_degiro_portfolios")
    def test_discover_action_renders_auth_challenge(self, discover):
        self.account.broker_password = "secret"
        self.account.save()
        discover.return_value = PortfolioDiscoveryResult(
            success=False,
            login_result=LoginResult(
                success=False,
                requires_2fa=True,
                two_factor_methods=["totp"],
                error_message="Code TOTP requis",
            ),
        )

        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "discover"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Code TOTP requis")
        self.assertTrue(response.context["challenge"].requires_2fa)
        self.assertEqual(response.context["challenge_action"], "discover")

    @patch("trading_accounts.views.discover_degiro_portfolios")
    def test_discover_action_forwards_totp_code_on_retry(self, discover):
        self.account.broker_password = "secret"
        self.account.save()
        discover.return_value = PortfolioDiscoveryResult(
            success=True,
            portfolios=[SimpleNamespace(int_account="123", base_currency="EUR")],
        )

        self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "discover"},
        )
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "discover", "totp_code": "123456"},
        )

        self.assertRedirects(
            response,
            f"{reverse('trading_accounts:account_manage', args=[self.account.pk])}#portfolios",
        )
        discover.assert_called_with(
            self.account,
            totp_code="123456",
            captcha_solution=None,
            challenge_state=None,
            sms_code=None,
            in_app_approved=False,
        )

    @patch("trading_accounts.views.discover_degiro_portfolios")
    def test_discover_action_reports_errors(self, discover):
        self.account.broker_password = "secret"
        self.account.save()
        discover.return_value = PortfolioDiscoveryResult(
            success=False, error_message="Erreur Degiro: indisponible"
        )

        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "discover"},
            follow=True,
        )

        self.assertContains(response, "Erreur Degiro: indisponible")

    def test_discover_action_requires_credentials(self):
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "discover"},
            follow=True,
        )

        self.assertContains(response, "abord les identifiants broker pour ce compte")

    @patch("trading_accounts.views.enqueue_sync_job")
    def test_sync_actions_queue_matching_job_kinds(self, enqueue):
        self.account.broker_username = "degiro-user"
        self.account.broker_password = "secret"
        self.account.save()

        self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "sync_full"},
        )
        self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "sync_incremental"},
        )

        self.assertEqual(
            set(TradingAccountSyncJob.objects.values_list('kind', flat=True)),
            {
                TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
                TradingAccountSyncJob.Kind.TRANSACTIONS_INCREMENTAL,
            },
        )
        self.assertEqual(enqueue.call_count, 2)

    def test_sync_action_without_credentials_redirects_to_manage_page(self):
        response = self.client.post(
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
            {"action": "sync_full"},
        )

        self.assertRedirects(
            response, reverse("trading_accounts:account_manage", args=[self.account.pk])
        )


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class SyncJobProgressViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("sync-view", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro",
            platform="DEGIRO",
        )
        self.client.force_login(self.user)

    def test_progress_page_renders_totp_challenge_for_a_waiting_job(self):
        self.account.broker_username = "degiro-user"
        self.account.broker_password = "secret"
        self.account.save()
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
            status=TradingAccountSyncJob.Status.AWAITING_AUTH,
            challenge_method="totp",
            auth_error="Code TOTP requis",
        )

        response = self.client.get(reverse("trading_accounts:sync_job_detail", args=[job.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Code TOTP")
        self.assertContains(response, 'name="totp_code"')

    def test_progress_page_return_link_points_to_job_history(self):
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
            status=TradingAccountSyncJob.Status.SUCCEEDED,
            origin_url='/trading-accounts/',
        )

        response = self.client.get(reverse("trading_accounts:sync_job_detail", args=[job.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'href="{reverse("trading_accounts:sync_job_history")}"',
        )
        self.assertNotContains(response, 'href="/trading-accounts/"')

    def test_progress_page_renders_the_stage_checklist(self):
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
            status=TradingAccountSyncJob.Status.RUNNING,
            stage=TradingAccountSyncJob.Stage.CASH_MOVEMENTS,
            progress_percent=88,
        )

        response = self.client.get(
            reverse("trading_accounts:sync_job_detail", args=[job.pk])
        )

        self.assertEqual(response.status_code, 200)
        for label in (
            "Connexion", "Positions", "Téléchargement",
            "Transactions", "Mouvements de cash", "Instruments",
        ):
            self.assertContains(response, label)
        self.assertContains(response, 'data-stage="cash_movements"')
        self.assertContains(response, 'data-stage="done"')

    def test_status_endpoint_exposes_the_current_stage(self):
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
            status=TradingAccountSyncJob.Status.RUNNING,
            stage=TradingAccountSyncJob.Stage.CASH_MOVEMENTS,
        )

        response = self.client.get(
            reverse("trading_accounts:sync_job_status", args=[job.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["stage"], "cash_movements")

    def test_progress_page_does_not_access_another_users_job(self):
        other_user = User.objects.create_user("other-sync", password="password")
        other_account = TradingAccount.objects.create(
            user=other_user,
            name="Private",
            platform="DEGIRO",
        )
        job = TradingAccountSyncJob.objects.create(
            account=other_account,
            kind=TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
        )

        response = self.client.get(
            reverse("trading_accounts:sync_job_detail", args=[job.pk])
        )

        self.assertEqual(response.status_code, 404)


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class SyncJobHistoryViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("sync-history", password="password")
        self.other_user = User.objects.create_user("sync-history-other", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro",
            platform="DEGIRO",
        )
        self.other_account = TradingAccount.objects.create(
            user=self.other_user,
            name="Compte tiers",
            platform="DEGIRO",
        )
        self.client.force_login(self.user)

    def test_history_page_lists_only_the_users_jobs(self):
        TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
            status=TradingAccountSyncJob.Status.SUCCEEDED,
            progress_percent=100,
        )
        TradingAccountSyncJob.objects.create(
            account=self.other_account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
            status=TradingAccountSyncJob.Status.FAILED,
        )

        response = self.client.get(reverse("trading_accounts:sync_job_history"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Degiro")
        self.assertContains(response, "Terminée")
        self.assertNotContains(response, "Compte tiers")
        self.assertTemplateUsed(response, "trading_accounts/sync_job_history.html")

    def test_history_page_filters_by_status(self):
        TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
            status=TradingAccountSyncJob.Status.SUCCEEDED,
        )
        TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
            status=TradingAccountSyncJob.Status.FAILED,
            error_message="Connexion refusée",
        )

        response = self.client.get(
            reverse("trading_accounts:sync_job_history"), {"status": "failed"}
        )

        self.assertEqual(response.status_code, 200)
        jobs = list(response.context["jobs"])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].status, TradingAccountSyncJob.Status.FAILED)
        self.assertContains(response, "Connexion refusée")

    def test_history_page_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("trading_accounts:sync_job_history"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class BrokerTransactionSyncViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("transaction-sync-view", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro",
            platform="DEGIRO",
        )
        self.client.force_login(self.user)

    @patch("trading_accounts.views.enqueue_sync_job")
    def test_full_and_incremental_buttons_queue_matching_job_kinds(self, enqueue):
        self.account.broker_username = "degiro-user"
        self.account.broker_password = "secret"
        self.account.save()

        full_response = self.client.post(
            reverse("trading_accounts:broker_transaction_sync_full", args=[self.account.pk])
        )
        incremental_response = self.client.post(
            reverse(
                "trading_accounts:broker_transaction_sync_incremental",
                args=[self.account.pk],
            )
        )

        self.assertEqual(full_response.status_code, 302)
        self.assertEqual(incremental_response.status_code, 302)
        self.assertEqual(
            set(TradingAccountSyncJob.objects.values_list('kind', flat=True)),
            {
                TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
                TradingAccountSyncJob.Kind.TRANSACTIONS_INCREMENTAL,
            },
        )
        self.assertEqual(enqueue.call_count, 2)

    def test_transaction_sync_starts_authentication_when_session_is_missing(self):
        response = self.client.post(
            reverse("trading_accounts:broker_transaction_sync_full", args=[self.account.pk])
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            reverse("trading_accounts:account_manage", args=[self.account.pk]),
        )

    @patch("trading_accounts.views.enqueue_sync_job")
    def test_transaction_sync_cannot_access_another_users_account(self, enqueue):
        other_user = User.objects.create_user("other-transaction-sync", password="password")
        other_account = TradingAccount.objects.create(
            user=other_user,
            name="Private",
            platform="DEGIRO",
        )

        response = self.client.post(
            reverse(
                "trading_accounts:broker_transaction_sync_incremental",
                args=[other_account.pk],
            )
        )

        self.assertEqual(response.status_code, 404)
        enqueue.assert_not_called()


class SyncJobWorkerTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user("sync-worker", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Worker account",
            platform="DEGIRO",
        )

    @patch("trading_accounts.sync_jobs.sync_positions")
    def test_worker_updates_progress_and_finishes_job(self, sync):
        sync.return_value = SyncResult(success=True, positions_synced=4)
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
        )

        _run_sync_job(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, TradingAccountSyncJob.Status.SUCCEEDED)
        self.assertEqual(job.positions_synced, 4)
        self.assertEqual(job.progress_message, "Synchronisation terminée.")

    @patch("trading_accounts.sync_jobs.sync_positions")
    def test_worker_saves_encrypted_state_while_waiting_for_totp(self, sync):
        sync.return_value = SyncResult(
            success=False,
            login_result=LoginResult(
                success=False,
                requires_2fa=True,
                two_factor_methods=["totp"],
                challenge_state={"pending_login": {"password": "broker-secret"}},
            ),
        )
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
        )

        _run_sync_job(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, TradingAccountSyncJob.Status.AWAITING_AUTH)
        self.assertEqual(job.challenge_method, "totp")
        self.assertNotIn("broker-secret", job._challenge_state)
        self.assertIn("broker-secret", job.challenge_state)

    @patch("trading_accounts.sync_jobs.sync_positions")
    def test_worker_resumes_a_job_left_awaiting_auth(self, sync):
        """A job re-queued after auth validation must actually run.

        The worker used to skip any job whose status was not QUEUED/RUNNING,
        so a job resumed from AWAITING_AUTH stayed stuck forever.
        """
        sync.return_value = SyncResult(success=True, positions_synced=1)
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
            status=TradingAccountSyncJob.Status.AWAITING_AUTH,
        )

        _run_sync_job(job.pk)

        job.refresh_from_db()
        sync.assert_called_once()
        self.assertEqual(job.status, TradingAccountSyncJob.Status.SUCCEEDED)
        self.assertEqual(job.positions_synced, 1)

    @patch("trading_accounts.sync_jobs.sync_transactions")
    @patch("trading_accounts.sync_jobs.sync_positions")
    def test_worker_reports_every_stage_of_a_transaction_sync(self, positions, transactions):
        positions.return_value = SyncResult(success=True, positions_synced=2)

        def report_stages(account, **kwargs):
            # Simulate the service reporting each persistence stage.
            for stage in ("download", "transactions", "cash_movements", "instruments"):
                kwargs["progress_callback"](stage, 100, 1, 1)
            return TransactionSyncResult(success=True, transactions_synced=3)

        transactions.side_effect = report_stages
        self.account.portfolio_snapshot_at = timezone.now()
        self.account.save()
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
        )
        observed_stages = []
        original_save = TradingAccountSyncJob.save

        def record_stage(instance, *args, **kwargs):
            if (instance.pk == job.pk and instance.stage and
                    (not observed_stages or observed_stages[-1] != instance.stage)):
                observed_stages.append(instance.stage)
            return original_save(instance, *args, **kwargs)

        with patch.object(TradingAccountSyncJob, "save", autospec=True, side_effect=record_stage):
            _run_sync_job(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, TradingAccountSyncJob.Status.SUCCEEDED)
        self.assertEqual(job.stage, TradingAccountSyncJob.Stage.DONE)
        # The worker must walk through every stage so the UI never looks stuck.
        self.assertEqual(
            observed_stages,
            [
                TradingAccountSyncJob.Stage.CONNECT,
                TradingAccountSyncJob.Stage.POSITIONS,
                TradingAccountSyncJob.Stage.DOWNLOAD,
                TradingAccountSyncJob.Stage.TRANSACTIONS,
                TradingAccountSyncJob.Stage.CASH_MOVEMENTS,
                TradingAccountSyncJob.Stage.INSTRUMENTS,
                TradingAccountSyncJob.Stage.DONE,
            ],
        )

    @patch("trading_accounts.sync_jobs.sync_transactions")
    @patch("trading_accounts.sync_jobs.sync_positions")
    def test_worker_reports_progress_while_positions_are_fetched(
        self, positions, transactions
    ):
        """The positions stage must report progress, not sit silent.

        A long positions fetch used to leave the job stuck on the "positions"
        stage with no progress updates, making the UI look frozen.
        """
        transactions.return_value = TransactionSyncResult(
            success=True, transactions_synced=0
        )

        def report_positions(account, **kwargs):
            kwargs["progress_callback"]("positions", 50, 1, 2)
            kwargs["progress_callback"]("positions", 100, 2, 2)
            return SyncResult(success=True, positions_synced=2)

        positions.side_effect = report_positions
        self.account.portfolio_snapshot_at = timezone.now()
        self.account.save()
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.TRANSACTIONS_FULL,
        )
        observed = []
        original_save = TradingAccountSyncJob.save

        def record(instance, *args, **kwargs):
            if instance.pk == job.pk and instance.stage == TradingAccountSyncJob.Stage.POSITIONS:
                observed.append((instance.progress_percent, instance.progress_message))
            return original_save(instance, *args, **kwargs)

        with patch.object(TradingAccountSyncJob, "save", autospec=True, side_effect=record):
            _run_sync_job(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, TradingAccountSyncJob.Status.SUCCEEDED, job.error_message)
        # The worker must forward positions progress instead of staying silent.
        self.assertIn((50, "Récupération des positions 1/2 · 50%"), observed)
        self.assertIn((100, "Récupération des positions 2/2 · 100%"), observed)

    @patch("trading_accounts.sync_jobs.sync_positions")
    def test_worker_marks_stage_done_for_a_positions_sync(self, sync):
        sync.return_value = SyncResult(success=True, positions_synced=4)
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
        )

        _run_sync_job(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, TradingAccountSyncJob.Status.SUCCEEDED)
        self.assertEqual(job.stage, TradingAccountSyncJob.Stage.DONE)

    @patch("trading_accounts.sync_jobs.sync_positions")
    def test_worker_records_a_message_for_empty_exception_text(self, sync):
        """A failure whose str() is empty must still explain itself in the UI.

        Some network exceptions stringify to an empty string; the job used to
        end up FAILED with no error message at all.
        """
        sync.side_effect = RuntimeError("")
        job = TradingAccountSyncJob.objects.create(
            account=self.account,
            kind=TradingAccountSyncJob.Kind.POSITIONS,
        )

        with patch("trading_accounts.sync_jobs.logger.exception"):
            _run_sync_job(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, TradingAccountSyncJob.Status.FAILED)
        self.assertTrue(job.error_message.strip())
        self.assertIn("RuntimeError", job.error_message)


class BrokerLoginServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("login-service", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Degiro",
            platform="DEGIRO",
            broker_username="broker@example.com",
        )

    @patch("trading_accounts.broker_service._build_client")
    def test_successful_login_persists_encrypted_session(self, build_client):
        session = SimpleNamespace(
            int_account=123,
            session_id="session-id",
            device_id="device-id",
            user_tokens=["token"],
        )
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.login = AsyncMock(return_value=SimpleNamespace(session=session))
        build_client.return_value = client

        result = login_to_broker(self.account, "broker-password")

        self.assertTrue(result.success)
        client.login.assert_awaited_once_with(
            username="broker@example.com",
            password="broker-password",
            solution=None,
        )
        self.account.refresh_from_db()
        saved_session = json.loads(self.account.session_token)
        self.assertEqual(saved_session["session_id"], "session-id")
        self.assertEqual(saved_session["user_tokens"], ["token"])
        self.assertTrue(self.account.has_valid_session)

    @patch("trading_accounts.broker_service._build_client")
    def test_totp_required_is_reported_without_persisting_session(self, build_client):
        from degiro_api.exceptions import TotpRequiredError

        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.login = AsyncMock(side_effect=TotpRequiredError("Need TOTP"))
        build_client.return_value = client

        result = login_to_broker(self.account, "broker-password")

        self.assertFalse(result.success)
        self.assertTrue(result.requires_2fa)
        self.assertEqual(result.two_factor_methods, ["totp"])
        self.account.refresh_from_db()
        self.assertFalse(self.account.has_valid_session)


class BourseDirectSessionRestoreTests(SimpleTestCase):
    """Session restore must accept the real /verify response shapes.

    The connector mocks ``{"valid": True}``, but the real Bourse Direct
    server answers a valid session with a redirect to the authenticated
    area (``{"redirect": "/fr/page/inventaire"}``). Treating that as a
    rejection forced a full re-login (and a fresh TOTP prompt) on every
    sync even though the saved session was still usable.
    """

    def make_client(self, verify_result):
        """Build a mocked client whose /verify returns *verify_result*."""
        client = MagicMock()
        client.set_session = MagicMock(return_value=True)
        client._prepare_login = AsyncMock(return_value=None)
        client.verify_session = AsyncMock(return_value=verify_result)
        return client

    def run_restore(self, client):
        from .broker_service import _restore_boursedirect_session

        account = SimpleNamespace(
            broker_username="trader@example.com",
            session_token='[{"name": "BDSESSION", "value": "token"}]',
        )
        return asyncio.run(_restore_boursedirect_session(client, account))

    def test_redirect_response_is_accepted_as_valid(self):
        client = self.make_client({"redirect": "/fr/page/inventaire"})

        self.assertTrue(self.run_restore(client))
        client.verify_session.assert_awaited_once()

    def test_explicit_valid_true_is_accepted(self):
        client = self.make_client({"valid": True})

        self.assertTrue(self.run_restore(client))

    def test_redirect_to_login_is_rejected(self):
        client = self.make_client({"redirect": "/fr/login"})

        self.assertFalse(self.run_restore(client))

    def test_explicit_invalid_is_rejected(self):
        client = self.make_client({"valid": False})

        self.assertFalse(self.run_restore(client))

    def test_waf_refresh_failure_does_not_block_verification(self):
        client = self.make_client({"redirect": "/fr/page/inventaire"})
        client._prepare_login = AsyncMock(side_effect=RuntimeError("waf down"))

        self.assertTrue(self.run_restore(client))
        client.verify_session.assert_awaited_once()


class BourseDirectChallengeCookieTests(TransactionTestCase):
    """2FA challenge cookies must only be re-injected for Bourse Direct.

    The challenge state comes from an encrypted session, but the domain of
    each cookie is still revalidated before re-injection (same rule as
    ``boursedirect_api``'s ``_is_boursedirect_domain``) so a tampered or
    corrupted state cannot plant cookies for foreign domains.
    """

    def setUp(self):
        self.user = User.objects.create_user("bd-user", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="Bourse Direct",
            platform="BOURSE_DIRECT",
            broker_username="trader@example.com",
        )
        self.account.broker_password = "fake-password"
        self.account.save()

    def make_client(self) -> MagicMock:
        """Build a mocked Bourse Direct client (never contacts the broker)."""
        client = MagicMock()
        client.session = MagicMock()
        client.session.cookies = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.login_with_2fa = AsyncMock(return_value={"success": True})
        client.list_portfolios = AsyncMock(return_value=[])
        return client

    def challenge_state(self, domains: list[str]) -> dict:
        """Challenge state with one cookie per requested domain."""
        return {
            "cookies": [
                {
                    "name": f"cookie-{index}",
                    "value": f"value-{index}",
                    "domain": domain,
                    "path": "/",
                }
                for index, domain in enumerate(domains)
            ]
        }

    def run_discovery(self, client: MagicMock, challenge_state: dict):
        """Run the Bourse Direct discovery with a mocked client class."""
        from .broker_service import discover_boursedirect_portfolios

        with patch("boursedirect_api.BourseDirectClient", return_value=client):
            return discover_boursedirect_portfolios(
                self.account, challenge_state=challenge_state, code="123456"
            )

    def test_boursedirect_domain_cookies_are_reinjected(self):
        client = self.make_client()

        result = self.run_discovery(
            client, self.challenge_state([".boursedirect.fr", "www.boursedirect.fr"])
        )

        self.assertTrue(result.success, result.error_message)
        injected = {
            call.kwargs["domain"] for call in client.session.cookies.set.call_args_list
        }
        self.assertEqual(injected, {".boursedirect.fr", "www.boursedirect.fr"})
        client.login_with_2fa.assert_awaited_once()

    def test_foreign_domain_cookies_are_not_reinjected(self):
        client = self.make_client()

        result = self.run_discovery(
            client,
            self.challenge_state([".boursedirect.fr", "evil.example.com"]),
        )

        self.assertTrue(result.success, result.error_message)
        injected = {
            call.kwargs["domain"] for call in client.session.cookies.set.call_args_list
        }
        self.assertEqual(injected, {".boursedirect.fr"})
        names = {call.args[0] for call in client.session.cookies.set.call_args_list}
        self.assertNotIn("cookie-1", names)

    def test_challenge_with_only_foreign_cookies_fails_clearly(self):
        client = self.make_client()

        result = self.run_discovery(
            client, self.challenge_state(["evil.example.com"])
        )

        self.assertFalse(result.success)
        self.assertIn("boursedirect.fr", result.error_message)
        client.session.cookies.set.assert_not_called()
        client.login_with_2fa.assert_not_awaited()


class EtoroIntegrationTests(TransactionTestCase):
    """eToro uses static API keys instead of a password login."""

    def setUp(self):
        self.user = User.objects.create_user("etoro-user", password="password")
        self.account = TradingAccount.objects.create(
            user=self.user,
            name="eToro",
            platform="ETORO",
        )
        self.account.broker_username = "api-key-value"
        self.account.broker_password = "user-key-value"
        self.account.session_token = json.dumps({"environment": "real"})
        self.account.save()
        self.portfolio = TradingPortfolio.objects.create(
            account=self.account,
            broker_portfolio_id="cid-123",
            name="eToro real account",
            account_type="real",
        )

    def make_position(self, instrument_id="1001", quantity=2.5):
        from connectors_contract.models import Position as ContractPosition

        return ContractPosition(
            account_id="cid-123",
            name="Apple",
            currency="USD",
            quantity=quantity,
            instrument_id=instrument_id,
            ticker="AAPL",
            current_price=150.0,
            market_value=375.0,
            unrealized_pl=25.0,
        )

    def make_contract_transaction(self, transaction_id="tx-1"):
        from connectors_contract.models import (
            TradeSide,
            TransactionKind,
        )
        from connectors_contract.models import Transaction as ContractTransaction

        return ContractTransaction(
            id=transaction_id,
            account_id="cid-123",
            date="2026-03-04T10:30:00+00:00",
            side=TradeSide.BUY,
            kind=TransactionKind.TRADE,
            currency="USD",
            instrument_id="1001",
            name="Apple",
            ticker="AAPL",
            quantity=3.0,
            price=12.5,
            fees=1.5,
        )

    def make_client(self, **overrides):
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.list_accounts = AsyncMock(
            return_value=[
                SimpleNamespace(
                    id="cid-123",
                    name="eToro real account (user)",
                    account_type="real",
                    base_currency="USD",
                    asset_count=None,
                )
            ]
        )
        client.list_positions = AsyncMock(return_value=[self.make_position()])
        client.get_cash = AsyncMock(
            return_value=[
                SimpleNamespace(currency="USD", available=500.0, unsettled=None, total=500.0)
            ]
        )
        client.list_transactions = AsyncMock(return_value=[self.make_contract_transaction()])
        for name, value in overrides.items():
            setattr(client, name, value)
        return client

    def test_etoro_platform_is_registered(self):
        self.assertEqual(SupportedPlatform.ETORO.code, "ETORO")
        self.assertEqual(SupportedPlatform.ETORO.api_module, "etoro_api")

    @patch("trading_accounts.broker_service._build_etoro_client")
    def test_discover_etoro_portfolios_lists_accounts(self, build_client):
        from .broker_service import discover_etoro_portfolios, store_etoro_portfolios

        client = self.make_client()
        build_client.return_value = client

        result = discover_etoro_portfolios(self.account)

        self.assertTrue(result.success)
        self.assertEqual(len(result.portfolios), 1)
        build_client.assert_called_once_with(self.account)
        count = store_etoro_portfolios(self.account, result.portfolios)
        self.assertEqual(count, 1)
        self.assertTrue(
            TradingPortfolio.objects.filter(
                account=self.account, broker_portfolio_id="cid-123"
            ).exists()
        )

    def test_discover_etoro_portfolios_requires_api_keys(self):
        from .broker_service import discover_etoro_portfolios

        self.account.broker_username = ""
        self.account.save()

        result = discover_etoro_portfolios(self.account)

        self.assertFalse(result.success)
        self.assertIn("clés API", result.error_message)

    @patch("trading_accounts.broker_service._build_etoro_client")
    def test_sync_positions_persists_etoro_positions_and_cash(self, build_client):
        client = self.make_client()
        build_client.return_value = client

        result = sync_positions(self.account, sync_ledger=False)

        self.assertTrue(result.success)
        self.assertEqual(result.positions_synced, 1)
        position = Position.objects.get(portfolio=self.portfolio)
        self.assertEqual(position.broker_position_id, "1001")
        self.assertEqual(position.currency, "USD")
        self.assertEqual(position.quantity, Decimal("2.5"))
        self.account.refresh_from_db()
        self.assertEqual(self.account.cash_balances["USD"]["total"], "500.0")

    @patch("trading_accounts.broker_service._build_etoro_client")
    def test_sync_transactions_persists_etoro_trades(self, build_client):
        client = self.make_client()
        build_client.return_value = client

        events = []
        result = sync_transactions(
            self.account,
            full_sync=True,
            progress_callback=lambda stage, percent, processed, total: events.append(
                (stage, percent)
            ),
        )

        self.assertTrue(result.success)
        self.assertEqual(result.transactions_synced, 1)
        # The worker's progress reporter expects (stage, percent, processed,
        # total); the eToro path must not call it with a different signature.
        self.assertIn(("transactions", 100), events)
        tx = TradingTransaction.objects.get(portfolio=self.portfolio)
        self.assertEqual(tx.broker_transaction_id, "tx-1")
        self.assertEqual(tx.side, TradingTransaction.Side.BUY)
        self.assertEqual(tx.kind, TradingTransaction.Kind.BUY)
        self.assertEqual(tx.currency, "USD")
        self.assertEqual(tx.quantity, Decimal("3.0"))

    @patch("trading_accounts.broker_service._build_etoro_client")
    def test_sync_transactions_reports_broker_errors(self, build_client):
        from etoro_api.exceptions import EtoroError

        client = self.make_client(
            list_transactions=AsyncMock(side_effect=EtoroError("unavailable"))
        )
        build_client.return_value = client

        with patch("trading_accounts.broker_service.logger.exception"):
            result = sync_transactions(self.account, full_sync=True)

        self.assertFalse(result.success)
        self.assertIn("Erreur eToro", result.error_message)

    def test_etoro_credentials_form_uses_api_key_labels(self):
        from .views import BrokerCredentialsForm

        form = BrokerCredentialsForm(instance=self.account)

        self.assertTrue(form.is_etoro)
        self.assertIn("API", form.fields["broker_username"].label)
        self.assertIn("user-key", form.fields["password"].widget.attrs["placeholder"])
        self.assertIn("etoro_environment", form.fields)

    def test_etoro_credentials_form_saves_environment(self):
        from .views import BrokerCredentialsForm

        form = BrokerCredentialsForm(
            {
                "broker_username": "new-api-key",
                "password": "new-user-key",
                "etoro_environment": "demo",
            },
            instance=self.account,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

        self.account.refresh_from_db()
        self.assertEqual(self.account.broker_username, "new-api-key")
        self.assertEqual(json.loads(self.account.session_token), {"environment": "demo"})
