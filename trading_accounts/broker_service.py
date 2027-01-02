"""Broker service layer: login, session management, and portfolio sync.

This module bridges the Django models with the degiro_api client library.
Broker calls run asynchronously; their results are saved by the synchronous
service wrappers after the network requests finish.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from asgiref.sync import sync_to_async
from cryptography.fernet import InvalidToken
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime

import httpx
from degiro_api import DegiroClient
from degiro_api.cash_classification import CashMovementKind, classify_cash_movement
from degiro_api.exceptions import (
    AccountBlockedError,
    BadCredentialsError,
    CaptchaRequiredError,
    DegiroError,
    InAppTotpRequiredError,
    SessionExpiredError,
    SmsRequiredError,
    TotpRequiredError,
)
from degiro_api.models import Session

from setup_platforms import SupportedPlatform

from .models import (
    BrokerInstrument,
    BrokerOrder,
    CashMovementRecord,
    Position,
    TradingAccount,
    TradingPortfolio,
    TradingTransaction,
    is_open_order_status,
)

logger = logging.getLogger(__name__)

# Default session duration (Degiro sessions typically last ~30 min idle)
DEFAULT_SESSION_DURATION = timedelta(minutes=30)


@dataclass
class LoginResult:
    """Result of a broker login attempt."""
    success: bool
    requires_2fa: bool = False
    requires_captcha: bool = False
    two_factor_methods: list[str] | None = None
    captcha_site_key: str | None = None
    captcha_image_data: str | None = None
    error_message: str | None = None
    session: Session | None = None
    challenge_state: dict[str, Any] | None = None


@dataclass
class SyncResult:
    """Result of a portfolio sync operation."""
    success: bool
    positions_synced: int = 0
    error_message: str | None = None
    login_result: LoginResult | None = None


@dataclass
class BourseDirectAccountSyncResult:
    """Result of a unified Bourse Direct account synchronization."""

    success: bool
    positions_synced: int = 0
    transactions_synced: int = 0
    orders_synced: int = 0
    error_message: str | None = None
    login_result: LoginResult | None = None


@dataclass
class TransactionSyncResult:
    """Result of a complete or incremental transaction synchronization."""

    success: bool
    transactions_synced: int = 0
    error_message: str | None = None
    login_result: LoginResult | None = None


@dataclass
class OrderSyncResult:
    """Result of an open-order synchronization."""

    success: bool
    orders_synced: int = 0
    error_message: str = ""
    login_result: LoginResult | None = None


@dataclass
class PortfolioDiscoveryResult:
    """Result of discovering portfolios from an authenticated broker account."""

    success: bool
    portfolios: list[Any] | None = None
    login_result: LoginResult | None = None
    error_message: str | None = None


def _is_boursedirect_domain(domain: str | None) -> bool:
    """Return True when *domain* belongs to the Bourse Direct site.

    Mirrors ``boursedirect_api.sessions.SessionManagementMixin.
    _is_boursedirect_domain`` (suffix match, leading dot tolerated). The
    connector keeps its own private copy, so the check is duplicated here
    to revalidate challenge-state cookies before re-injection.
    """
    if not domain:
        return False
    normalized = domain.lstrip(".").lower()
    return normalized == "boursedirect.fr" or normalized.endswith(".boursedirect.fr")


async def _restore_boursedirect_session(client: Any, account: TradingAccount) -> bool:
    """Restore and verify a previously saved Bourse Direct session.

    The application owns persistence and passes the encrypted session token
    back to the connector. When a valid session is found, the caller can skip
    the full login + 2FA flow entirely.

    Returns ``True`` when the restored session is usable. Any failure
    (no saved session, invalid cookies, expired session) returns
    ``False`` so the caller falls back to a fresh login. Each failure path
    is logged at WARNING level with its reason so the sync logs reveal why
    a TOTP prompt keeps coming back.
    """
    try:
        session_token = json.loads(account.session_token) if account.session_token else None
        restored = bool(
            session_token and client.set_session(session_token)
        )
    except Exception as exc:  # noqa: BLE001 - any restore failure means "login fresh"
        logger.warning(
            "Bourse Direct: restauration de session impossible (%s: %s); "
            "reconnexion complète avec 2FA.",
            type(exc).__name__, exc,
        )
        return False
    if not restored:
        logger.warning(
            "Bourse Direct: aucune session sauvegardée pour "
            "%s; reconnexion complète avec 2FA.", account.broker_username
        )
        return False
    # The Bourse Direct WAF refuses auth-endpoint POSTs (403) unless the
    # fingerprint cookies are present. restore_session() only reloads the
    # persisted cookies (BDSESSION + whatever was saved); the WAF cookies
    # are re-established by fetching the login page, exactly like the
    # connector's _prepare_login() does before a fresh login.
    try:
        await client._prepare_login()
    except Exception as exc:  # noqa: BLE001 - WAF cookie refresh is best-effort
        logger.warning(
            "Bourse Direct: échec du rafraîchissement des cookies WAF "
            "(%s: %s); vérification de session probablement refusée.",
            type(exc).__name__, exc,
        )
    try:
        result = await client.verify_session()
    except Exception as exc:  # noqa: BLE001 - verification failure means "login fresh"
        # Capture the response body when available: a WAF refusal (HTML) and
        # a backend session rejection (JSON) need different follow-ups.
        response = getattr(exc, "response", None)
        body = ""
        if response is not None:
            try:
                body = response.text[:300]
            except Exception:  # noqa: BLE001 - body capture is best-effort
                body = ""
        logger.warning(
            "Bourse Direct: vérification de session en échec (%s: %s); "
            "corps de réponse: %r; reconnexion complète avec 2FA.",
            type(exc).__name__, exc, body,
        )
        return False
    # The real server answers a valid session with a redirect to the
    # authenticated area (e.g. {"redirect": "/fr/page/inventaire"}), not
    # {"valid": True} (the connector's mocked shape). A redirect to the
    # login page — or an explicit invalid marker — means the session is
    # dead and a fresh login is required.
    if result.get("valid") is False or "login" in str(
        result.get("redirect", "")
    ).lower():
        logger.warning(
            "Bourse Direct: session restaurée mais rejetée par le broker "
            "(réponse /verify: %s); reconnexion complète avec 2FA.", result
        )
        return False
    logger.info("Bourse Direct: session sauvegardée restaurée et validée.")
    return True


async def _persist_boursedirect_session(client: Any, account: TradingAccount) -> None:
    """Store the connector's in-memory session in the application's session field."""
    session_token = client.export_session()
    if not isinstance(session_token, list) or not session_token:
        return
    account.session_token = json.dumps(session_token)
    await sync_to_async(account.save)(
        update_fields=["_session_token", "updated_at"]
    )


async def _async_discover_boursedirect_portfolios(
    account: TradingAccount,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> PortfolioDiscoveryResult:
    """Login to Bourse Direct and read its Socket.IO portfolio event."""
    from boursedirect_api import BourseDirectClient
    from boursedirect_api.exceptions import BourseDirectError

    client = BourseDirectClient()
    authenticated = False
    try:
        async with client:
            if not challenge_state and await _restore_boursedirect_session(client, account):
                authenticated = True
            elif challenge_state:
                # Revalidate each cookie's domain before re-injection: the
                # challenge state is encrypted, but a cookie pointing at a
                # foreign domain must never be planted in the client.
                cookies = [
                    cookie
                    for cookie in challenge_state.get("cookies", [])
                    if _is_boursedirect_domain(cookie.get("domain"))
                ]
                if not cookies:
                    return PortfolioDiscoveryResult(
                        success=False,
                        error_message=(
                            "Session Bourse Direct invalide : aucun cookie "
                            "appartenant au domaine boursedirect.fr. "
                            "Relancez la connexion."
                        ),
                    )
                for cookie in cookies:
                    client.session.cookies.set(
                        cookie["name"],
                        cookie["value"],
                        domain=cookie.get("domain"),
                        path=cookie.get("path", "/"),
                    )
                client._username = account.broker_username
                client._two_factor_pending = True
                await client.login_with_2fa(
                    account.broker_username,
                    account.broker_password,
                    code or "",
                    method=method,
                )
                authenticated = True
            else:
                response = await client.login(
                    account.broker_username, account.broker_password
                )
                if response.get("two_factor_required"):
                    active = await client.get_2fa_active_systems()
                    methods = [
                        str(item.get("type", "")).lower()
                        for item in active.get("systems", [])
                        if isinstance(item, dict) and item.get("enabled") is True
                    ]
                    selected_method = next(
                        (candidate for candidate in ("totp", "sms", "email") if candidate in methods),
                        "totp",
                    )
                    cookies = [
                        {
                            "name": cookie.name,
                            "value": cookie.value,
                            "domain": cookie.domain,
                            "path": cookie.path,
                        }
                        for cookie in client.session.cookies.jar
                    ]
                    return PortfolioDiscoveryResult(
                        success=False,
                        login_result=LoginResult(
                            success=False,
                            requires_2fa=True,
                            two_factor_methods=[selected_method],
                            error_message="Validation à deux facteurs requise.",
                            challenge_state={"cookies": cookies},
                        ),
                    )
                authenticated = True
            await _persist_boursedirect_session(client, account)
            portfolios = await client.list_portfolios()
            return PortfolioDiscoveryResult(success=True, portfolios=portfolios)
    except BourseDirectError as exc:
        return PortfolioDiscoveryResult(
            success=False,
            login_result=(
                LoginResult(
                    success=False,
                    requires_2fa=True,
                    two_factor_methods=[method],
                    error_message="Code de validation incorrect, veuillez réessayer.",
                    challenge_state=challenge_state,
                )
                if challenge_state and not authenticated
                else None
            ),
            error_message=str(exc),
        )
    except Exception as exc:
        logger.exception("Bourse Direct portfolio discovery failed")
        return PortfolioDiscoveryResult(success=False, error_message=str(exc))


def discover_boursedirect_portfolios(
    account: TradingAccount,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> PortfolioDiscoveryResult:
    """Synchronously authenticate to Bourse Direct and list portfolios."""
    return asyncio.run(
        _async_discover_boursedirect_portfolios(account, challenge_state, code, method)
    )


def store_boursedirect_portfolios(account: TradingAccount, portfolios: list[Any]) -> int:
    """Upsert discovered Bourse Direct portfolios and deactivate stale entries."""
    from django.db import transaction

    from .models import TradingPortfolio

    discovered_ids: set[str] = set()
    with transaction.atomic():
        for item in portfolios:
            broker_id = str(item.id)
            discovered_ids.add(broker_id)
            TradingPortfolio.objects.update_or_create(
                account=account,
                broker_portfolio_id=broker_id,
                defaults={
                    "name": item.label or item.id,
                    "account_type": item.account_type,
                    "asset_count": item.asset_count,
                    "is_active": True,
                },
            )
        account.portfolios.exclude(broker_portfolio_id="").exclude(
            broker_portfolio_id__in=discovered_ids
        ).update(is_active=False)
        legacy = account.portfolios.filter(broker_portfolio_id="").first()
        if legacy:
            if not legacy.positions.exists() and not legacy.transactions.exists():
                legacy.delete()
            else:
                legacy.name = "Données historiques (avant découverte)"
                legacy.save(update_fields=["name", "updated_at"])
    return len(discovered_ids)


async def _async_discover_degiro_portfolios(
    account: TradingAccount,
    session_data: dict[str, Any],
) -> list[Any]:
    """List the portfolios available to the logged-in Degiro account."""
    client = _build_client(account)
    async with client:
        session = Session(
            int_account=session_data["int_account"],
            session_id=session_data["session_id"],
            username=account.broker_username,
            device_id=session_data.get("device_id", ""),
            user_tokens=session_data.get("user_tokens", []),
        )
        client.set_session(session)
        return await client.get_portfolios()


def discover_degiro_portfolios(
    account: TradingAccount,
    *,
    totp_code: str | None = None,
    captcha_solution: str | None = None,
    challenge_state: dict[str, Any] | None = None,
    sms_code: str | None = None,
    in_app_approved: bool = False,
) -> PortfolioDiscoveryResult:
    """Discover Degiro portfolios using the stored session, logging in if needed.

    Degiro exposes a single portfolio per account (its ``intAccount``), so the
    discovery result is used to create or refresh that portfolio locally.
    Challenge parameters are forwarded so a 2FA/captcha prompt can be resumed.
    """
    try:
        portfolios = _fetch_with_auto_login(
            account,
            lambda session: _async_discover_degiro_portfolios(account, session),
            totp_code=totp_code,
            captcha_solution=captcha_solution,
            challenge_state=challenge_state,
            sms_code=sms_code,
            in_app_approved=in_app_approved,
        )
    except DegiroError as exc:
        logger.exception("Degiro portfolio discovery failed")
        return PortfolioDiscoveryResult(success=False, error_message=f"Erreur Degiro: {exc}")

    if isinstance(portfolios, LoginResult):
        return PortfolioDiscoveryResult(success=False, login_result=portfolios)
    return PortfolioDiscoveryResult(success=True, portfolios=portfolios)


def store_degiro_portfolios(account: TradingAccount, portfolios: list[Any]) -> int:
    """Upsert discovered Degiro portfolios and deactivate stale entries."""
    from django.db import transaction

    from .models import TradingPortfolio

    discovered_ids: set[str] = set()
    with transaction.atomic():
        for item in portfolios:
            broker_id = str(item.int_account)
            discovered_ids.add(broker_id)
            name = f"Compte {broker_id}"
            if item.base_currency:
                name = f"Compte {broker_id} ({item.base_currency})"
            TradingPortfolio.objects.update_or_create(
                account=account,
                broker_portfolio_id=broker_id,
                defaults={"name": name, "is_active": True},
            )
        account.portfolios.exclude(broker_portfolio_id="").exclude(
            broker_portfolio_id__in=discovered_ids
        ).update(is_active=False)
        legacy = account.portfolios.filter(broker_portfolio_id="").first()
        if legacy:
            if not legacy.positions.exists() and not legacy.transactions.exists():
                legacy.delete()
            else:
                legacy.name = "Données historiques (avant découverte)"
                legacy.save(update_fields=["name", "updated_at"])
    return len(discovered_ids)


def _build_etoro_client(account: TradingAccount) -> Any:
    """Build an EtoroClient from the stored API keys.

    eToro authenticates with two static API keys: ``broker_username`` holds
    the ``x-api-key`` and ``broker_password`` holds the ``x-user-key``.
    """
    from etoro_api import EtoroClient

    return EtoroClient(
        account.broker_username,
        account.broker_password,
        environment=_etoro_environment(account),
    )


def _etoro_environment(account: TradingAccount) -> str:
    """Return the eToro environment ("real" or "demo") for this account."""
    try:
        data = json.loads(account.session_token) if account.session_token else {}
    except (json.JSONDecodeError, TypeError, ValueError, InvalidToken):
        data = {}
    if isinstance(data, dict) and data.get("environment") == "demo":
        return "demo"
    return "real"


def _etoro_portfolio(account: TradingAccount, portfolio: TradingPortfolio) -> TradingPortfolio:
    """Return the portfolio matching the account's eToro environment.

    eToro exposes one trading account per environment; the environment is
    stored in the (encrypted) session token as ``{"environment": ...}``.
    """
    environment = _etoro_environment(account)
    match = portfolio.account.portfolios.filter(
        is_active=True, account_type=environment
    ).first()
    return match or portfolio


async def _async_discover_etoro_portfolios(account: TradingAccount) -> list[Any]:
    """List the eToro trading account(s) visible with the stored API keys."""
    client = _build_etoro_client(account)
    async with client:
        return await client.list_accounts()


def discover_etoro_portfolios(account: TradingAccount) -> PortfolioDiscoveryResult:
    """Discover eToro portfolios using the stored API keys.

    eToro uses static API keys instead of a password login, so there is no
    2FA/captcha challenge and no session to persist.
    """
    if not account.has_credentials:
        return PortfolioDiscoveryResult(
            success=False,
            error_message="Configurez les clés API eToro (API key et user key).",
        )
    try:
        portfolios = asyncio.run(_async_discover_etoro_portfolios(account))
    except Exception as exc:
        logger.exception("eToro portfolio discovery failed")
        return PortfolioDiscoveryResult(success=False, error_message=f"Erreur eToro: {exc}")
    return PortfolioDiscoveryResult(success=True, portfolios=portfolios)


def store_etoro_portfolios(account: TradingAccount, portfolios: list[Any]) -> int:
    """Upsert discovered eToro accounts and deactivate stale entries."""
    from django.db import transaction

    from .models import TradingPortfolio

    discovered_ids: set[str] = set()
    with transaction.atomic():
        for item in portfolios:
            broker_id = str(item.id)
            discovered_ids.add(broker_id)
            TradingPortfolio.objects.update_or_create(
                account=account,
                broker_portfolio_id=broker_id,
                defaults={
                    "name": item.name or f"Compte {broker_id}",
                    "account_type": item.account_type or "",
                    "asset_count": item.asset_count or 0,
                    "is_active": True,
                },
            )
        account.portfolios.exclude(broker_portfolio_id="").exclude(
            broker_portfolio_id__in=discovered_ids
        ).update(is_active=False)
        legacy = account.portfolios.filter(broker_portfolio_id="").first()
        if legacy:
            if not legacy.positions.exists() and not legacy.transactions.exists():
                legacy.delete()
            else:
                legacy.name = "Données historiques (avant découverte)"
                legacy.save(update_fields=["name", "updated_at"])
    return len(discovered_ids)


def _export_challenge_state(client: DegiroClient, method: str) -> dict[str, Any]:
    state = client.export_auth_state()
    state["challenge_method"] = method
    return state


def _captcha_image_data(payload: dict[str, Any]) -> str | None:
    """Accept only inline raster images from a broker CAPTCHA payload."""
    for key in ("captchaImage", "captcha_image", "imageData", "image"):
        value = payload.get(key)
        if not isinstance(value, str):
            continue
        if re.fullmatch(r"data:image/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/=_-]+", value):
            return value
        if re.fullmatch(r"[A-Za-z0-9+/=_-]{64,}", value):
            return f"data:image/png;base64,{value}"
    return None


def _build_client(account: TradingAccount) -> DegiroClient:
    """Build a DegiroClient configured for the given account."""
    # Restore device_id and user_tokens from stored session if available
    device_id = None
    user_tokens = None
    
    if account._session_token:
        try:
            session_data = json.loads(account.session_token)
            device_id = session_data.get("device_id")
            user_tokens = session_data.get("user_tokens")
        except (json.JSONDecodeError, TypeError, InvalidToken):
            pass
    
    return DegiroClient(
        device_id=device_id,
        user_tokens=user_tokens,
        timeout=60.0,
    )


async def _async_login(
    account: TradingAccount,
    password: str,
    totp_code: str | None = None,
    captcha_solution: str | None = None,
    challenge_state: dict[str, Any] | None = None,
    sms_code: str | None = None,
    in_app_approved: bool = False,
) -> LoginResult:
    """Perform async login to the broker.
    
    Args:
        account: The trading account with broker_username set.
        password: The broker password (decrypted by the caller).
        totp_code: Optional 2FA code if required.
    
    Returns:
        LoginResult indicating success or what's needed next.
    """
    client = _build_client(account)
    if challenge_state:
        client.restore_auth_state(challenge_state)
    
    try:
        async with client:
            try:
                method = challenge_state.get("challenge_method") if challenge_state else None
                if method == "totp" and totp_code:
                    result = await client.login_totp(totp_code)
                elif method == "sms" and sms_code:
                    result = await client.login_sms(sms_code)
                elif method == "in_app" and in_app_approved:
                    result = await client.login_in_app(timeout=90, poll_interval=3)
                else:
                    result = await client.login(
                        username=account.broker_username,
                        password=password,
                        solution=captcha_solution,
                    )
            except TotpRequiredError:
                if not totp_code or method == "totp":
                    return LoginResult(
                        success=False,
                        requires_2fa=True,
                        two_factor_methods=["totp"],
                        error_message=(
                            "Code TOTP incorrect, veuillez réessayer."
                            if totp_code else "Code TOTP requis"
                        ),
                        challenge_state=_export_challenge_state(client, "totp"),
                    )
                result = await client.login_totp(totp_code, solution=captcha_solution)
            except (SmsRequiredError, InAppTotpRequiredError) as challenge:
                method = "sms" if isinstance(challenge, SmsRequiredError) else "in_app"
                if method == "sms":
                    await client.request_sms_code()
                else:
                    await client.request_in_app_token()
                return LoginResult(
                    success=False,
                    requires_2fa=True,
                    two_factor_methods=[method],
                    error_message=(
                        "Code SMS requis" if method == "sms"
                        else "Validation dans l’application du broker requise"
                    ),
                    challenge_state=_export_challenge_state(client, method),
                )

            return LoginResult(success=True, session=result.session)

    except CaptchaRequiredError as captcha_error:
        site_key = None
        try:
            async with _build_client(account) as settings_client:
                settings = await settings_client.get_login_settings()
                site_key = settings.get("siteKey") or settings.get("captchaSiteKey")
        except DegiroError:
            logger.info("Could not retrieve broker CAPTCHA settings")
        return LoginResult(
            success=False,
            requires_captcha=True,
            captcha_site_key=str(site_key) if site_key else None,
            captcha_image_data=_captcha_image_data(captcha_error.payload),
            error_message="Le broker demande une validation CAPTCHA.",
            challenge_state=_export_challenge_state(client, "captcha"),
        )
    except TotpRequiredError:
        return LoginResult(
            success=False,
            requires_2fa=True,
            two_factor_methods=["totp"],
            error_message="Code TOTP requis",
            challenge_state=_export_challenge_state(client, "totp"),
        )
    except SmsRequiredError:
        return LoginResult(
            success=False,
            requires_2fa=True,
            two_factor_methods=["sms"],
            error_message="Code SMS requis",
            challenge_state=_export_challenge_state(client, "sms"),
        )
    except InAppTotpRequiredError:
        return LoginResult(
            success=False,
            requires_2fa=True,
            two_factor_methods=["in_app"],
            error_message="Validation dans l’application du broker requise",
            challenge_state=_export_challenge_state(client, "in_app"),
        )
    except BadCredentialsError:
        method = challenge_state.get("challenge_method") if challenge_state else None
        if (totp_code and client.export_auth_state().get("pending_login")) or method in {"totp", "sms"}:
            method = "totp" if totp_code else method
            return LoginResult(
                success=False,
                requires_2fa=True,
                two_factor_methods=[method],
                error_message="Code de validation incorrect, veuillez réessayer.",
                challenge_state=_export_challenge_state(client, method),
            )
        return LoginResult(success=False, error_message="Identifiants incorrects")
    except AccountBlockedError:
        return LoginResult(success=False, error_message="Compte bloqué - contactez Degiro")
    except DegiroError as e:
        method = challenge_state.get("challenge_method") if challenge_state else None
        if method in {"totp", "sms", "in_app"} and (
            totp_code or sms_code or in_app_approved
        ):
            return LoginResult(
                success=False,
                requires_2fa=True,
                two_factor_methods=[method],
                error_message=str(e),
                challenge_state=_export_challenge_state(client, method),
            )
        logger.exception("Degiro login error")
        return LoginResult(success=False, error_message=f"Erreur Degiro: {e}")


def login_to_broker(
    account: TradingAccount,
    password: str,
    totp_code: str | None = None,
    captcha_solution: str | None = None,
    challenge_state: dict[str, Any] | None = None,
    sms_code: str | None = None,
    in_app_approved: bool = False,
) -> LoginResult:
    """Synchronous wrapper for broker login.
    
    Call this from Django views.
    """
    result = asyncio.run(
        _async_login(
            account,
            password,
            totp_code,
            captcha_solution,
            challenge_state,
            sms_code,
            in_app_approved,
        )
    )
    if result.success and result.session is not None:
        session = result.session
        account.session_token = json.dumps({
            "int_account": session.int_account,
            "session_id": session.session_id,
            "device_id": session.device_id,
            "user_tokens": session.user_tokens,
        })
        account.session_expires_at = timezone.now() + DEFAULT_SESSION_DURATION
        account.save(update_fields=['_session_token', 'session_expires_at', 'updated_at'])
    return result


async def _fetch_broker_data(
    account: TradingAccount,
    session_data: dict[str, Any],
) -> tuple[list[Any], dict[str, Any], Any, dict[str, Any]]:
    """Fetch current positions, cash balances and the exchange dictionary."""
    client = _build_client(account)
    async with client:
        session = Session(
            int_account=session_data["int_account"],
            session_id=session_data["session_id"],
            username=account.broker_username,
            device_id=session_data.get("device_id", ""),
            user_tokens=session_data.get("user_tokens", []),
        )
        client.set_session(session)
        positions = await client.get_positions(with_product_info=True)
        cash = await client.get_cash()
        try:
            exchanges = await client.get_exchanges()
        except DegiroError:
            # Exchange names are best-effort metadata; a dictionary failure
            # must not fail the whole position sync.
            logger.exception("Degiro exchange dictionary fetch failed")
            exchanges = {}
    return positions, {
        currency: {
            'total': str(balance.total), 'flatex_cash': str(balance.flatex_cash),
            'unsettled_cash': str(balance.unsettled_cash),
        } for currency, balance in cash.balances.items()
    }, cash.as_of, exchanges


async def _fetch_transactions(
    account: TradingAccount,
    session_data: dict[str, Any],
    from_date: date,
    to_date: date,
) -> tuple[list[Any], Any, list[Any]]:
    """Fetch transaction history, cash movements and account info."""
    client = _build_client(account)
    async with client:
        session = Session(
            int_account=session_data["int_account"],
            session_id=session_data["session_id"],
            username=account.broker_username,
            device_id=session_data.get("device_id", ""),
            user_tokens=session_data.get("user_tokens", []),
        )
        client.set_session(session)
        account_info = await client.get_account_info()
        transactions = await client.get_transactions(
            from_date=from_date,
            to_date=to_date,
            with_product_info=True,
        )
        try:
            exchanges = await client.get_exchanges()
        except DegiroError:
            # Exchange names are best-effort metadata; a dictionary failure
            # must not fail the whole transaction sync.
            logger.exception("Degiro exchange dictionary fetch failed")
            exchanges = {}
        try:
            cash_movements = await client.get_cash_movements(
                from_date=from_date, to_date=to_date
            )
        except DegiroError:
            # Cash ledger is best-effort: a failed movements fetch must not
            # fail the whole transaction sync.
            logger.exception("Degiro cash movements fetch failed")
            cash_movements = []
    return transactions, account_info, cash_movements, exchanges


def _stored_session_data(account: TradingAccount) -> dict[str, Any] | None:
    if not account._session_token:
        return None
    try:
        data = json.loads(account.session_token)
    except (json.JSONDecodeError, TypeError, ValueError, InvalidToken):
        return None
    if not isinstance(data, dict) or not {"int_account", "session_id"}.issubset(data):
        return None
    return data


def _clear_session(account: TradingAccount) -> None:
    account.session_token = ""
    account.session_expires_at = None
    account.save(update_fields=["_session_token", "session_expires_at", "updated_at"])


def _network_error_message(error: httpx.HTTPError) -> str:
    """Build a readable French message for a network failure.

    httpx exceptions often stringify to an empty string (e.g. timeouts),
    which used to leave the sync UI with no explanation at all.
    """
    detail = str(error).strip()
    if isinstance(error, httpx.TimeoutException):
        return "Erreur réseau : le broker Degiro n’a pas répondu dans les temps. Réessayez."
    if isinstance(error, httpx.ConnectError):
        return "Erreur réseau : impossible de joindre le broker Degiro. Vérifiez votre connexion."
    if detail:
        return f"Erreur réseau : {detail}"
    return (
        "Erreur réseau : la connexion au broker Degiro a échoué. "
        "Vérifiez votre connexion et réessayez."
    )


def _fetch_with_auto_login(
    account: TradingAccount,
    fetch,
    *,
    totp_code: str | None = None,
    captcha_solution: str | None = None,
    challenge_state: dict[str, Any] | None = None,
    sms_code: str | None = None,
    in_app_approved: bool = False,
):
    """Use a stored token first; re-authenticate only when it is absent or rejected."""
    session_data = _stored_session_data(account)
    if session_data:
        try:
            return asyncio.run(fetch(session_data))
        except SessionExpiredError:
            logger.info("Stored broker session was rejected; re-authenticating")
            _clear_session(account)
    elif account._session_token:
        _clear_session(account)

    if not account.has_credentials:
        return LoginResult(success=False, error_message="Configurez les identifiants du broker.")

    login_result = login_to_broker(
        account,
        account.broker_password,
        totp_code,
        captcha_solution,
        challenge_state,
        sms_code,
        in_app_approved,
    )
    if not login_result.success:
        return login_result

    session_data = _stored_session_data(account)
    if not session_data:
        _clear_session(account)
        return LoginResult(success=False, error_message="Le broker n’a pas fourni de session valide.")
    try:
        return asyncio.run(fetch(session_data))
    except SessionExpiredError:
        _clear_session(account)
        return LoginResult(success=False, error_message="Le broker a immédiatement rejeté la nouvelle session.")


def sync_positions(
    account: TradingAccount,
    *,
    portfolio: TradingPortfolio | None = None,
    sync_ledger: bool = True,
    progress_callback=None,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> SyncResult:
    """Fetch broker records asynchronously and persist them synchronously."""
    portfolio = portfolio or account.portfolios.filter(is_active=True).first()
    if portfolio is None:
        return SyncResult(
            success=False,
            error_message=(
                "Aucun portefeuille découvert pour ce compte. "
                "Lancez la découverte des portefeuilles du broker."
            ),
        )
    if portfolio.account_id != account.pk:
        return SyncResult(success=False, error_message="Le portefeuille ne correspond pas au compte.")
    if account.platform == SupportedPlatform.ETORO.code:
        return _sync_etoro_positions(
            account, portfolio, sync_ledger=sync_ledger,
            progress_callback=progress_callback,
        )
    if account.platform == SupportedPlatform.BOURSE_DIRECT.code:
        return sync_boursedirect_positions(
            account,
            portfolio=portfolio,
            progress_callback=progress_callback,
            challenge_state=challenge_state,
            code=code,
            method=method,
        )
    try:
        if progress_callback:
            progress_callback("positions", 0, 0, 0)
        positions = _fetch_with_auto_login(
            account, lambda session: _fetch_broker_data(account, session)
        )
    except DegiroError as e:
        logger.exception("Degiro sync error")
        return SyncResult(
            success=False,
            error_message=f"Erreur Degiro: {e}",
        )
    except httpx.HTTPError as e:
        # Network failures are not DegiroError; report them readably instead
        # of letting an empty message reach the UI.
        logger.exception("Degiro network error during positions sync")
        return SyncResult(
            success=False,
            error_message=_network_error_message(e),
        )

    if isinstance(positions, LoginResult):
        return SyncResult(
            success=False,
            error_message=positions.error_message,
            login_result=positions,
        )

    positions, cash_balances, _cash_as_of, exchanges = positions
    if progress_callback:
        progress_callback("positions", 100, len(positions), len(positions))
    synced_count = _persist_positions(portfolio, positions)
    _persist_instruments(account.platform, positions, exchanges)
    # cash_as_of is the date of the last cash movement, not the timestamp of
    # this portfolio request. Keep the actual request/snapshot time here.
    snapshot_at = timezone.now()
    account.cash_balances = cash_balances
    account.portfolio_snapshot_at = snapshot_at
    account.last_sync_at = timezone.now()
    account.save(update_fields=['last_sync_at', 'cash_balances', 'portfolio_snapshot_at', 'updated_at'])
    portfolio.last_sync_at = snapshot_at
    portfolio.save(update_fields=["last_sync_at", "updated_at"])
    # Keep the transaction ledger bounded by this portfolio snapshot date.
    if sync_ledger:
        sync_transactions(
            account, portfolio=portfolio, full_sync=False,
            to_date=snapshot_at.date(),
            progress_callback=progress_callback,
        )
    return SyncResult(success=True, positions_synced=synced_count)


def sync_transactions(
    account: TradingAccount,
    *,
    portfolio: TradingPortfolio | None = None,
    full_sync: bool,
    to_date: date | None = None,
    progress_callback=None,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> TransactionSyncResult:
    """Synchronize the full transaction history or the latest known period."""
    if account.platform not in (
        SupportedPlatform.DEGIRO.code,
        SupportedPlatform.ETORO.code,
        SupportedPlatform.BOURSE_DIRECT.code,
    ):
        return TransactionSyncResult(
            success=False,
            error_message=(
                f"Le connecteur {account.platform_name} ne prend pas encore "
                "en charge la synchronisation des transactions."
            ),
        )
    requested_portfolio = portfolio
    portfolio = portfolio or account.portfolios.filter(is_active=True).first()
    if portfolio is None:
        return TransactionSyncResult(
            success=False,
            error_message=(
                "Aucun portefeuille découvert pour ce compte. "
                "Lancez la découverte des portefeuilles du broker."
            ),
        )
    if portfolio.account_id != account.pk:
        return TransactionSyncResult(success=False, error_message="Le portefeuille ne correspond pas au compte.")
    if account.platform == SupportedPlatform.ETORO.code:
        return _sync_etoro_transactions(account, portfolio, full_sync, to_date, progress_callback)
    if account.platform == SupportedPlatform.BOURSE_DIRECT.code:
        portfolios = (
            [requested_portfolio]
            if requested_portfolio is not None
            else list(account.portfolios.filter(is_active=True).order_by("pk"))
        )
        if not portfolios:
            return TransactionSyncResult(
                success=False,
                error_message="Aucun portefeuille actif trouvé pour ce compte.",
            )

        total_synced = 0
        for broker_portfolio in portfolios:
            result = _sync_boursedirect_transactions(
                account,
                broker_portfolio,
                full_sync,
                to_date,
                progress_callback,
                challenge_state=challenge_state,
                code=code,
                method=method,
            )
            if not result.success:
                return result
            total_synced += result.transactions_synced
        return TransactionSyncResult(
            success=True,
            transactions_synced=total_synced,
        )
    if full_sync:
        from_date = date(1970, 1, 1)
    else:
        # Incremental window: resume from the latest known record in either
        # ledger (trades or cash movements), or from the epoch when empty.
        latest_trade = TradingTransaction.objects.filter(
            portfolio=portfolio
        ).aggregate(latest=Max("timestamp"))["latest"]
        latest_cash = CashMovementRecord.objects.filter(
            portfolio=portfolio
        ).aggregate(latest=Max("timestamp"))["latest"]
        latest_date = max(
            (stamp for stamp in (latest_trade, latest_cash) if stamp),
            default=None,
        )
        from_date = latest_date.date() if latest_date else date(1970, 1, 1)

    to_date = to_date or timezone.localdate()
    try:
        fetch_result = _fetch_with_auto_login(
            account,
            lambda session: _fetch_transactions(account, session, from_date, to_date),
        )
    except DegiroError as exc:
        logger.exception("Degiro transaction sync error")
        return TransactionSyncResult(
            success=False,
            error_message=f"Erreur Degiro: {exc}",
        )
    except httpx.HTTPError as exc:
        # Network failures are not DegiroError; report them readably instead
        # of letting an empty message reach the UI.
        logger.exception("Degiro network error during transaction sync")
        return TransactionSyncResult(
            success=False,
            error_message=_network_error_message(exc),
        )

    if isinstance(fetch_result, LoginResult):
        return TransactionSyncResult(
            success=False,
            error_message=fetch_result.error_message,
            login_result=fetch_result,
        )

    transactions, account_info, cash_movements, exchanges = fetch_result
    base_currency = account_info.base_currency

    def report(stage: str, percent: int, processed: int, total: int) -> None:
        if progress_callback:
            progress_callback(stage, percent, processed, total)

    report("download", 100, len(transactions), len(transactions))
    synced_count = _persist_transactions(
        portfolio, transactions, base_currency,
        progress_callback=(
            lambda percent, processed, total: report(
                "transactions", percent, processed, total
            )
            if progress_callback else None
        ),
    )
    report("cash_movements", 100, len(cash_movements), len(cash_movements))
    _persist_cash_movements(portfolio, cash_movements, account_info)
    report("instruments", 100, len(transactions), len(transactions))
    _persist_instruments(account.platform, transactions, exchanges)
    return TransactionSyncResult(success=True, transactions_synced=synced_count)


async def _async_fetch_etoro_data(account: TradingAccount, account_id: str) -> tuple[list[Any], list[Any]]:
    """Fetch eToro positions and cash balances without accessing the ORM."""
    client = _build_etoro_client(account)
    async with client:
        positions = await client.list_positions(account_id)
        cash = await client.get_cash(account_id)
    return positions, cash


async def _async_fetch_etoro_transactions(
    account: TradingAccount,
    account_id: str,
    from_date: date,
    to_date: date,
) -> list[Any]:
    """Fetch eToro trade history for the given window."""
    client = _build_etoro_client(account)
    async with client:
        return await client.list_transactions(
            account_id, from_date=from_date, to_date=to_date
        )


def _sync_etoro_positions(
    account: TradingAccount,
    portfolio: TradingPortfolio,
    *,
    sync_ledger: bool,
    progress_callback=None,
) -> SyncResult:
    """Synchronize eToro positions and cash using the stored API keys."""
    if not account.has_credentials:
        return SyncResult(
            success=False,
            error_message="Configurez les clés API eToro (API key et user key).",
        )
    try:
        if progress_callback:
            progress_callback("positions", 0, 0, 0)
        positions, cash = asyncio.run(
            _async_fetch_etoro_data(account, portfolio.broker_portfolio_id)
        )
    except Exception as exc:
        logger.exception("eToro sync error")
        return SyncResult(success=False, error_message=f"Erreur eToro: {exc}")

    if progress_callback:
        progress_callback("positions", 100, len(positions), len(positions))
    synced_count = _persist_etoro_positions(portfolio, positions)
    snapshot_at = timezone.now()
    account.cash_balances = {
        balance.currency: {
            "total": str(balance.total if balance.total is not None else balance.available),
            "available": str(balance.available),
            "unsettled": str(balance.unsettled) if balance.unsettled is not None else None,
        }
        for balance in cash
    }
    account.portfolio_snapshot_at = snapshot_at
    account.last_sync_at = snapshot_at
    account.save(update_fields=["last_sync_at", "cash_balances", "portfolio_snapshot_at", "updated_at"])
    portfolio.last_sync_at = snapshot_at
    portfolio.save(update_fields=["last_sync_at", "updated_at"])
    if sync_ledger:
        sync_transactions(
            account, portfolio=portfolio, full_sync=False,
            to_date=snapshot_at.date(),
            progress_callback=progress_callback,
        )
    return SyncResult(success=True, positions_synced=synced_count)


def _persist_etoro_positions(portfolio: TradingPortfolio, positions: list[Any]) -> int:
    """Persist normalized eToro positions; eToro exposes one row per instrument."""
    existing_ids: set[str] = set()
    for position in positions:
        if not position.quantity:
            continue
        broker_id = position.instrument_id or position.name
        if not broker_id:
            continue
        existing_ids.add(broker_id)
        Position.objects.update_or_create(
            portfolio=portfolio,
            broker_position_id=broker_id,
            defaults={
                "instrument_id": position.instrument_id or "",
                "name": position.name or "",
                "ticker": position.ticker or "",
                "isin": position.isin or "",
                "market": position.market or "",
                "currency": position.currency or "USD",
                "quantity": Decimal(str(position.quantity)),
                "current_price": (
                    Decimal(str(position.current_price))
                    if position.current_price is not None else None
                ),
                "market_value": (
                    Decimal(str(position.market_value))
                    if position.market_value is not None else None
                ),
                "average_cost": (
                    Decimal(str(position.average_cost))
                    if position.average_cost is not None else None
                ),
                "unrealized_pl": (
                    Decimal(str(position.unrealized_pl))
                    if position.unrealized_pl is not None else None
                ),
            },
        )
    Position.objects.filter(portfolio=portfolio).exclude(
        broker_position_id__in=existing_ids
    ).delete()
    return len(existing_ids)


def _sync_etoro_transactions(
    account: TradingAccount,
    portfolio: TradingPortfolio,
    full_sync: bool,
    to_date: date | None,
    progress_callback,
) -> TransactionSyncResult:
    """Synchronize eToro trade history using the stored API keys."""
    if not account.has_credentials:
        return TransactionSyncResult(
            success=False,
            error_message="Configurez les clés API eToro (API key et user key).",
        )
    if full_sync:
        from_date = date(1970, 1, 1)
    else:
        latest_date = TradingTransaction.objects.filter(
            portfolio=portfolio
        ).aggregate(latest=Max("timestamp"))["latest"]
        from_date = latest_date.date() if latest_date else date(1970, 1, 1)
    to_date = to_date or timezone.localdate()
    try:
        transactions = asyncio.run(
            _async_fetch_etoro_transactions(
                account, portfolio.broker_portfolio_id, from_date, to_date
            )
        )
    except Exception as exc:
        logger.exception("eToro transaction sync error")
        return TransactionSyncResult(success=False, error_message=f"Erreur eToro: {exc}")

    synced_count = _persist_etoro_transactions(
        portfolio,
        transactions,
        progress_callback=(
            lambda percent, processed, total: progress_callback(
                "transactions", percent, processed, total
            )
            if progress_callback else None
        ),
    )
    return TransactionSyncResult(success=True, transactions_synced=synced_count)


def _persist_etoro_transactions(
    portfolio: TradingPortfolio,
    transactions: list[Any],
    progress_callback=None,
) -> int:
    """Persist normalized eToro trades (all in USD, kind TRADE)."""
    from connectors_contract.models import TradeSide

    synced_count = 0
    total = len(transactions)
    last_percent = -1
    for index, transaction_item in enumerate(transactions, start=1):
        timestamp = parse_datetime(transaction_item.date)
        if timestamp is None:
            continue
        if timezone.is_naive(timestamp):
            timestamp = timezone.make_aware(timestamp)
        side = (
            TradingTransaction.Side.BUY
            if transaction_item.side == TradeSide.BUY
            else TradingTransaction.Side.SELL
            if transaction_item.side == TradeSide.SELL
            else TradingTransaction.Side.OTHER
        )
        defaults = {
            "timestamp": timestamp,
            "broker_instrument_id": str(transaction_item.instrument_id or ""),
            "side": side,
            "kind": (
                TradingTransaction.Kind.BUY
                if side == TradingTransaction.Side.BUY
                else TradingTransaction.Kind.SELL
                if side == TradingTransaction.Side.SELL
                else TradingTransaction.Kind.OTHER
            ),
            "quantity": (
                Decimal(str(abs(transaction_item.quantity)))
                if transaction_item.quantity is not None else Decimal(0)
            ),
            "price": (
                Decimal(str(transaction_item.price))
                if transaction_item.price is not None else Decimal(0)
            ),
            "currency": transaction_item.currency or "USD",
            "broker_transaction_fee": (
                Decimal(str(transaction_item.fees)) if transaction_item.fees is not None else None
            ),
            "broker_transaction_fee_currency": transaction_item.currency or "USD",
        }
        if transaction_item.id:
            TradingTransaction.objects.update_or_create(
                portfolio=portfolio,
                broker_transaction_id=str(transaction_item.id),
                defaults=defaults,
            )
        else:
            TradingTransaction.objects.create(portfolio=portfolio, **defaults)
        synced_count += 1
        if progress_callback and total:
            percent = int(index * 100 / total)
            if percent != last_percent or index == total:
                progress_callback(percent, index, total)
                last_percent = percent
    return synced_count


def _persist_positions(portfolio: TradingPortfolio, positions: list[Any]) -> int:
    existing_ids = set()
    for position in positions:
        if getattr(position, 'position_type', 'PRODUCT') == 'CASH':
            continue
        if not getattr(position, 'id', None) or not getattr(position, 'size', 0):
            continue
        broker_id = (
            str(position.id)
        )
        existing_ids.add(broker_id)
        Position.objects.update_or_create(
            portfolio=portfolio,
            broker_position_id=broker_id,
            defaults={
                'instrument_id': str(position.id),
                'name': getattr(getattr(position, 'product', None), 'name', '') or '',
                'ticker': getattr(getattr(position, 'product', None), 'symbol', '') or '',
                'isin': getattr(getattr(position, 'product', None), 'isin', '') or '',
                'market': '', 'currency': 'EUR', 'quantity': position.size,
                'current_price': position.price, 'market_value': position.value,
                'average_cost': position.break_even_price,
                'unrealized_pl': position.unrealized_pl_base,
            },
        )
    Position.objects.filter(portfolio=portfolio).exclude(
        broker_position_id__in=existing_ids
    ).delete()
    return len(existing_ids)


def _persist_transactions(
    portfolio: TradingPortfolio,
    transactions: list[Any],
    base_currency: str,
    progress_callback=None,
) -> int:
    synced_count = 0
    dated_transactions = [
        (parse_datetime(item.date), item) for item in transactions
    ]
    dated_transactions = [(stamp, item) for stamp, item in dated_transactions if stamp]
    dated_transactions.sort(key=lambda pair: pair[0])
    total = len(dated_transactions)
    last_percent = -1
    # SQLite serializes writers: committing in bounded batches keeps write
    # locks short so the UI polling job status never hits "database is locked".
    batch: list[tuple[Any, Any]] = []
    for transaction_index, (timestamp, transaction_item) in enumerate(dated_transactions, start=1):
        batch.append((timestamp, transaction_item))
        if len(batch) >= _PERSIST_BATCH_SIZE:
            synced_count += _commit_transaction_batch(portfolio, batch, base_currency)
            batch = []
        if timezone.is_naive(timestamp):
            timestamp = timezone.make_aware(timestamp)
        if progress_callback and total:
            percent = int(transaction_index * 100 / total)
            if percent != last_percent or transaction_index == total:
                progress_callback(percent, transaction_index, total)
                last_percent = percent
    if batch:
        synced_count += _commit_transaction_batch(portfolio, batch, base_currency)
    return synced_count


# Number of ledger rows committed per SQLite transaction during a sync.
_PERSIST_BATCH_SIZE = 200


def _commit_transaction_batch(
    portfolio: TradingPortfolio,
    batch: list[tuple[Any, Any]],
    base_currency: str,
) -> int:
    """Classify and upsert one batch of transactions inside a single transaction."""
    synced_count = 0
    with transaction.atomic():
        for timestamp, record in batch:
            if timezone.is_naive(timestamp):
                timestamp = timezone.make_aware(timestamp)
            product = record.product
            transaction_kind = getattr(record, 'kind', None)
            transaction_kind = getattr(transaction_kind, 'value', transaction_kind)
            transaction_type_id = getattr(record, 'transaction_type_id', None)
            if transaction_kind:
                kind_text = str(transaction_kind).lower()
                if 'dividend' in kind_text:
                    kind = TradingTransaction.Kind.DIVIDEND
                elif 'cashin' in kind_text or 'cash_in' in kind_text or 'cash-in' in kind_text:
                    kind = TradingTransaction.Kind.CASHIN
                elif 'cashout' in kind_text or 'cash_out' in kind_text or 'cash-out' in kind_text:
                    kind = TradingTransaction.Kind.CASHOUT
                elif 'transfer' in kind_text:
                    amount = getattr(record, 'total_in_base_currency', 0) or 0
                    kind = TradingTransaction.Kind.CASHIN if float(amount) >= 0 else TradingTransaction.Kind.CASHOUT
                else:
                    kind = TradingTransaction.Kind.OTHER
            elif transaction_type_id in (100, 107, 114):
                kind = TradingTransaction.Kind.DIVIDEND
            elif transaction_type_id is not None and 200 <= transaction_type_id <= 299:
                amount = getattr(record, 'total_in_base_currency', 0) or 0
                kind = TradingTransaction.Kind.CASHIN if float(amount) >= 0 else TradingTransaction.Kind.CASHOUT
            elif record.is_buy:
                kind = TradingTransaction.Kind.BUY
            elif record.is_sell:
                kind = TradingTransaction.Kind.SELL
            else:
                kind = TradingTransaction.Kind.OTHER
            defaults = {
                'timestamp': timestamp,
                'broker_instrument_id': str(record.product_id or ''),
                'side': (
                    TradingTransaction.Side.BUY if record.is_buy
                    else TradingTransaction.Side.SELL if record.is_sell
                    else TradingTransaction.Side.OTHER
                ),
                'kind': kind,
                'quantity': Decimal(str(record.quantity)),
                'price': Decimal(str(record.price)),
                'currency': getattr(product, 'currency', '') or base_currency,
                'currency_exchange_fee': (
                    Decimal(str(record.auto_fx_fee_in_base_currency))
                    if record.auto_fx_fee_in_base_currency else None
                ),
                'exchange_rate': (
                    Decimal(str(record.fx_rate)) if record.fx_rate else None
                ),
                'broker_transaction_fee': (
                    Decimal(str(record.fee_in_base_currency))
                    if record.fee_in_base_currency else None
                ),
                'broker_transaction_fee_currency': base_currency,
            }
            transaction_id = str(record.id) if record.id else None
            if transaction_id is None:
                TradingTransaction.objects.create(portfolio=portfolio, **defaults)
            else:
                TradingTransaction.objects.update_or_create(
                    portfolio=portfolio,
                    broker_transaction_id=transaction_id,
                    defaults=defaults,
                )
            synced_count += 1
    return synced_count


# Categories stored in the cash ledger; sweeps are internal bookkeeping and
# are excluded (they would double-count cash already reflected in balances).
_CASH_LEDGER_KINDS = {
    CashMovementKind.DIVIDEND: CashMovementRecord.Kind.DIVIDEND,
    CashMovementKind.DIVIDEND_TAX: CashMovementRecord.Kind.DIVIDEND_TAX,
    CashMovementKind.CASHIN: CashMovementRecord.Kind.CASHIN,
    CashMovementKind.CASHOUT: CashMovementRecord.Kind.CASHOUT,
    CashMovementKind.FEE: CashMovementRecord.Kind.FEE,
    CashMovementKind.INTEREST: CashMovementRecord.Kind.INTEREST,
    CashMovementKind.FX: CashMovementRecord.Kind.FX,
    CashMovementKind.UNKNOWN: CashMovementRecord.Kind.UNKNOWN,
}


def _persist_cash_movements(
    portfolio: TradingPortfolio,
    movements: list[Any],
    account_info: Any,
) -> int:
    """Classify and store Degiro cash movements (dividends, taxes, cash in/out).

    Each movement is classified from its multilanguage label by the
    connector, converted to the account base currency using the account's
    Degiro FX rates when available, and upserted on the broker movement id.
    Internal sweeps and movements without an amount are skipped.
    """
    base_currency = account_info.base_currency
    synced_count = 0
    # Commit in bounded batches to keep SQLite write locks short.
    batch: list[Any] = []
    for movement in movements:
        batch.append(movement)
        if len(batch) >= _PERSIST_BATCH_SIZE:
            synced_count += _commit_cash_movement_batch(
                portfolio, batch, account_info, base_currency
            )
            batch = []
    if batch:
        synced_count += _commit_cash_movement_batch(
            portfolio, batch, account_info, base_currency
        )
    return synced_count


def _commit_cash_movement_batch(
    portfolio: TradingPortfolio,
    batch: list[Any],
    account_info: Any,
    base_currency: str,
) -> int:
    """Classify and upsert one batch of cash movements inside a transaction."""
    synced_count = 0
    with transaction.atomic():
        for movement in batch:
            kind = classify_cash_movement(movement)
            record_kind = _CASH_LEDGER_KINDS.get(kind)
            if record_kind is None:  # SWEEP: internal bookkeeping
                continue
            if movement.change is None:
                continue
            timestamp = parse_datetime(movement.date)
            if timestamp is None:
                continue
            if timezone.is_naive(timestamp):
                timestamp = timezone.make_aware(timestamp)
            if movement.currency == base_currency:
                amount_in_base = Decimal(str(movement.change))
            else:
                converted = account_info.convert_to_base(
                    float(movement.change), movement.currency
                )
                amount_in_base = (
                    Decimal(str(round(converted, 8))) if converted is not None else None
                )
            defaults = {
                "timestamp": timestamp,
                "kind": record_kind,
                "description": (movement.description or "")[:500],
                "currency": movement.currency or base_currency,
                "amount": Decimal(str(movement.change)),
                "amount_in_base": amount_in_base,
                "base_currency": base_currency,
            }
            CashMovementRecord.objects.update_or_create(
                portfolio=portfolio,
                broker_movement_id=str(movement.id),
                defaults=defaults,
            )
            synced_count += 1
    return synced_count


def _persist_instruments(
    platform: str,
    records: list[Any],
    exchanges: dict[str, Any],
) -> int:
    """Upsert the global instrument reference table from synced records.

    Accepts transactions (``product_id`` + ``product``) or positions
    (``id`` + ``product``). Each record carries its broker instrument id
    and, when enriched, the product metadata; the exchange dictionary
    resolves the product's ``exchangeId`` to a market name/MIC/country.
    Records without product metadata are skipped.
    """
    synced_count = 0
    # Commit in bounded batches to keep SQLite write locks short.
    batch: list[Any] = []
    for record in records:
        batch.append(record)
        if len(batch) >= _PERSIST_BATCH_SIZE:
            synced_count += _commit_instrument_batch(platform, batch, exchanges)
            batch = []
    if batch:
        synced_count += _commit_instrument_batch(platform, batch, exchanges)
    return synced_count


def _commit_instrument_batch(
    platform: str,
    batch: list[Any],
    exchanges: dict[str, Any],
) -> int:
    """Upsert one batch of instruments inside a single transaction."""
    synced_count = 0
    with transaction.atomic():
        for record in batch:
            product = getattr(record, "product", None)
            if product is None:
                continue
            product_id = (
                getattr(record, "product_id", None)
                or getattr(record, "id", None)
            )
            if not product_id:
                continue
            exchange_id = str(getattr(product, "exchange_id", "") or "")
            exchange = exchanges.get(exchange_id) if exchange_id else None
            defaults = {
                "name": getattr(product, "name", "") or "",
                "ticker": getattr(product, "symbol", "") or "",
                "isin": getattr(product, "isin", "") or "",
                "currency": getattr(product, "currency", "") or "",
                "market_name": getattr(exchange, "name", "") or "",
                "market_mic": getattr(exchange, "mic_code", "") or "",
                "market_country": getattr(exchange, "country", "") or "",
            }
            BrokerInstrument.objects.update_or_create(
                platform=platform,
                broker_instrument_id=str(product_id),
                defaults=defaults,
            )
            synced_count += 1
    return synced_count


def _parse_boursedirect_datetime(value: Any):
    """Parse a Bourse Direct ISO date string into an aware datetime.

    Args:
        value: Raw date string from the connector, or None.

    Returns:
        An aware datetime, or None when the value is missing or unparseable.
    """
    if not value or not isinstance(value, str):
        return None
    parsed = parse_datetime(value)
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed)
    return parsed


def _parse_degiro_datetime(value: Any):
    """Parse a Degiro ISO date string into an aware datetime.

    Degiro timestamps carry no offset: they are wall-clock times in the
    user's timezone, so naive values are made aware in the active
    timezone (``TIME_ZONE``) rather than UTC.

    Args:
        value: Raw date string from the connector, or None.

    Returns:
        An aware datetime, or None when the value is missing or unparseable.
    """
    if not value or not isinstance(value, str):
        return None
    parsed = parse_datetime(value)
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _decimal_or_none(value: Any) -> Decimal | None:
    """Convert a connector numeric value to Decimal, tolerating None."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def _persist_orders(portfolio: TradingPortfolio, orders: list[Any]) -> int:
    """Upsert connector orders into BrokerOrder rows.

    Args:
        portfolio: Portfolio the orders belong to.
        orders: Connector ``Order`` objects.

    Returns:
        Number of orders persisted.
    """
    synced = 0
    with transaction.atomic():
        for order in orders:
            broker_order_id = str(getattr(order, "uuid", "") or "")
            if not broker_order_id:
                continue
            side = (
                BrokerOrder.Side.SELL
                if str(getattr(order, "side", "")).lower() == "sell"
                else BrokerOrder.Side.BUY
            )
            status = str(getattr(order, "status", "") or "")
            BrokerOrder.objects.update_or_create(
                portfolio=portfolio,
                broker_order_id=broker_order_id,
                defaults={
                    "side": side,
                    "order_type": str(getattr(order, "order_type", "") or ""),
                    "status": status,
                    "is_open": is_open_order_status(status),
                    "instrument_name": str(
                        getattr(order, "instrument_name", "") or ""
                    )[:255],
                    "isin": str(getattr(order, "isin", "") or "")[:20],
                    "ticker": str(getattr(order, "ticker", "") or "")[:50],
                    "currency": str(getattr(order, "currency", "") or "")[:10],
                    "mic": str(getattr(order, "mic", "") or "")[:20],
                    "quantity_asked": _decimal_or_none(
                        getattr(order, "quantity_asked", None)
                    ),
                    "quantity_left": _decimal_or_none(
                        getattr(order, "quantity_left", None)
                    ),
                    "quantity_traded": _decimal_or_none(
                        getattr(order, "quantity_traded", None)
                    ),
                    "limit_price": _decimal_or_none(
                        getattr(order, "limit_price", None)
                    ),
                    "stop_price": _decimal_or_none(
                        getattr(order, "stop_price", None)
                    ),
                    "execution_price": _decimal_or_none(
                        getattr(order, "execution_price", None)
                    ),
                    "settlement": str(getattr(order, "settlement", "") or "")[:10],
                    "creation_date": _parse_boursedirect_datetime(
                        getattr(order, "creation_date", None)
                    ),
                    "validity_date": _parse_boursedirect_datetime(
                        getattr(order, "validity_date", None)
                    ),
                    "execution_date": _parse_boursedirect_datetime(
                        getattr(order, "execution_date", None)
                    ),
                    "is_cancellable": bool(
                        getattr(order, "is_cancellable", False)
                    ),
                },
            )
            synced += 1
    return synced


async def _async_fetch_boursedirect_transactions(
    account: TradingAccount,
    portfolio: TradingPortfolio,
    from_date: date,
    to_date: date,
    *,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> tuple[list[Any] | None, list[Any], TransactionSyncResult]:
    """Fetch WebSocket executions and HTML account-history operations.

    The account-history rows are the reliable source for older buy/sell
    executions; the WebSocket remains useful for live order updates.

    Returns:
        An ``(orders, history, result)`` tuple. ``orders`` is None when the
        fetch failed; ``result`` then carries the error or the 2FA challenge.
    """
    from boursedirect_api import BourseDirectClient
    from boursedirect_api.exceptions import BourseDirectError

    client = BourseDirectClient()
    authenticated = False
    try:
        async with client:
            if not challenge_state and await _restore_boursedirect_session(client, account):
                authenticated = True
            elif challenge_state:
                cookies = [
                    cookie
                    for cookie in challenge_state.get("cookies", [])
                    if _is_boursedirect_domain(cookie.get("domain"))
                ]
                if not cookies:
                    return None, [], TransactionSyncResult(
                        success=False,
                        error_message=(
                            "Session Bourse Direct invalide : aucun cookie "
                            "appartenant au domaine boursedirect.fr. "
                            "Relancez la connexion."
                        ),
                    )
                for cookie in cookies:
                    client.session.cookies.set(
                        cookie["name"],
                        cookie["value"],
                        domain=cookie.get("domain"),
                        path=cookie.get("path", "/"),
                    )
                client._username = account.broker_username
                client._two_factor_pending = True
                await client.login_with_2fa(
                    account.broker_username,
                    account.broker_password,
                    code or "",
                    method=method,
                )
                authenticated = True
            else:
                response = await client.login(
                    account.broker_username, account.broker_password
                )
                if response.get("two_factor_required"):
                    active = await client.get_2fa_active_systems()
                    methods = [
                        str(item.get("type", "")).lower()
                        for item in active.get("systems", [])
                        if isinstance(item, dict) and item.get("enabled") is True
                    ]
                    selected_method = next(
                        (
                            candidate
                            for candidate in ("totp", "sms", "email")
                            if candidate in methods
                        ),
                        "totp",
                    )
                    cookies = [
                        {
                            "name": cookie.name,
                            "value": cookie.value,
                            "domain": cookie.domain,
                            "path": cookie.path,
                        }
                        for cookie in client.session.cookies.jar
                    ]
                    return None, [], TransactionSyncResult(
                        success=False,
                        login_result=LoginResult(
                            success=False,
                            requires_2fa=True,
                            two_factor_methods=[selected_method],
                            error_message="Validation à deux facteurs requise.",
                            challenge_state={"cookies": cookies},
                        ),
                    )
                authenticated = True
            await _persist_boursedirect_session(client, account)
            orders = await client.list_transactions(
                portfolio.broker_portfolio_id,
                from_date=from_date,
                to_date=to_date,
            )
            history = await client.get_cash_movements(
                portfolio.broker_portfolio_id,
                from_date=from_date,
                to_date=to_date,
            )
            return orders, history, TransactionSyncResult(success=True)
    except BourseDirectError as exc:
        return None, [], TransactionSyncResult(
            success=False,
            login_result=(
                LoginResult(
                    success=False,
                    requires_2fa=True,
                    two_factor_methods=[method],
                    error_message="Code de validation incorrect, veuillez réessayer.",
                    challenge_state=challenge_state,
                )
                if challenge_state and not authenticated
                else None
            ),
            error_message=(
                "Code de validation incorrect, veuillez réessayer."
                if challenge_state and not authenticated
                else f"Erreur Bourse Direct : {exc}"
            ),
        )
    except Exception as exc:  # noqa: BLE001 - broker/network failures are shown in UI
        logger.exception("Bourse Direct transaction sync failed")
        return None, [], TransactionSyncResult(
            success=False, error_message=f"Erreur Bourse Direct : {exc}"
        )


def _persist_boursedirect_transactions(
    portfolio: TradingPortfolio,
    orders: list[Any],
    progress_callback=None,
) -> int:
    """Persist one TradingTransaction row per Bourse Direct execution.

    Each order's ``trades`` list becomes one row keyed by
    ``<order uuid>:<index>`` (stable across runs, deduped by the upsert).
    Orders without trades are skipped. The instrument reference is upserted
    on (platform, ISIN) with an order-uuid fallback.

    Args:
        portfolio: Portfolio the executions belong to.
        orders: Connector ``Order`` objects with their ``trades``.
        progress_callback: Optional ``(percent, processed, total)`` hook.

    Returns:
        Number of transactions persisted.
    """
    synced_count = 0
    total = sum(len(getattr(order, "trades", None) or []) for order in orders)
    last_percent = -1
    with transaction.atomic():
        for order in orders:
            order_uuid = str(getattr(order, "uuid", "") or "")
            if not order_uuid:
                continue
            side_text = str(getattr(order, "side", "") or "").lower()
            side = (
                TradingTransaction.Side.BUY
                if side_text == "buy"
                else TradingTransaction.Side.SELL
                if side_text == "sell"
                else TradingTransaction.Side.OTHER
            )
            kind = (
                TradingTransaction.Kind.BUY
                if side == TradingTransaction.Side.BUY
                else TradingTransaction.Kind.SELL
                if side == TradingTransaction.Side.SELL
                else TradingTransaction.Kind.OTHER
            )
            currency = str(getattr(order, "currency", "") or "EUR")
            broker_instrument_id = str(
                getattr(order, "isin", "") or order_uuid
            )[:100]
            for index, trade in enumerate(getattr(order, "trades", None) or []):
                timestamp = _parse_boursedirect_datetime(
                    getattr(trade, "date", None)
                )
                if timestamp is None:
                    continue
                quantity = _decimal_or_none(getattr(trade, "quantity", None))
                price = _decimal_or_none(getattr(trade, "price", None))
                if quantity is None or price is None:
                    continue
                TradingTransaction.objects.update_or_create(
                    portfolio=portfolio,
                    broker_transaction_id=f"{order_uuid}:{index}",
                    defaults={
                        "timestamp": timestamp,
                        "broker_instrument_id": broker_instrument_id,
                        "side": side,
                        "kind": kind,
                        "quantity": quantity,
                        "price": price,
                        "currency": currency[:10],
                    },
                )
                synced_count += 1
                if progress_callback and total:
                    percent = int(synced_count * 100 / total)
                    if percent != last_percent or synced_count == total:
                        progress_callback(percent, synced_count, total)
                        last_percent = percent
            _upsert_boursedirect_instrument(
                portfolio.account.platform, order, broker_instrument_id
            )
    return synced_count


def _persist_boursedirect_account_history_trades(
    portfolio: TradingPortfolio,
    movements: list[Any],
) -> int:
    """Persist buy/sell rows from Bourse Direct's account-history HTML."""

    synced_count = 0
    with transaction.atomic():
        for movement in movements:
            kind_value = getattr(getattr(movement, "kind", None), "value", None)
            kind_value = str(kind_value or getattr(movement, "kind", ""))
            if kind_value != "TRADE":
                continue

            operation = str(getattr(movement, "operation", "") or "").upper()
            side = (
                TradingTransaction.Side.BUY
                if operation.startswith("ACHAT")
                else TradingTransaction.Side.SELL
                if operation.startswith("VENTE")
                else TradingTransaction.Side.OTHER
            )
            if side == TradingTransaction.Side.OTHER:
                continue

            quantity = getattr(movement, "quantity", None)
            price = getattr(movement, "price", None)
            operation_date = getattr(movement, "operation_date", None)
            if quantity is None or price is None or not isinstance(operation_date, date):
                continue

            quantity = abs(Decimal(str(quantity)))
            price = Decimal(str(price))
            instrument_id = str(getattr(movement, "instrument_id", "") or "")[:100]
            if not instrument_id:
                instrument_id = str(getattr(movement, "broker_movement_id", "") or "")[:100]

            timestamp = timezone.make_aware(
                datetime.combine(operation_date, datetime.min.time()),
                timezone.get_current_timezone(),
            )
            duplicate = TradingTransaction.objects.filter(
                portfolio=portfolio,
                timestamp__date=operation_date,
                broker_instrument_id=instrument_id,
                side=side,
                quantity=quantity,
                price=price,
            ).exists()
            if duplicate:
                continue

            TradingTransaction.objects.update_or_create(
                portfolio=portfolio,
                broker_transaction_id=str(movement.broker_movement_id),
                defaults={
                    "timestamp": timestamp,
                    "broker_instrument_id": instrument_id,
                    "side": side,
                    "kind": (
                        TradingTransaction.Kind.BUY
                        if side == TradingTransaction.Side.BUY
                        else TradingTransaction.Kind.SELL
                    ),
                    "quantity": quantity,
                    "price": price,
                    "currency": "EUR",
                },
            )
            BrokerInstrument.objects.update_or_create(
                platform=portfolio.account.platform,
                broker_instrument_id=instrument_id,
                defaults={
                    "name": str(getattr(movement, "label", "") or "")[:255],
                    "ticker": instrument_id[:50],
                    "isin": "",
                    "currency": "EUR",
                    "market_name": "",
                    "market_mic": "",
                    "market_country": "",
                },
            )
            synced_count += 1
    return synced_count


def _upsert_boursedirect_instrument(
    platform: str, order: Any, broker_instrument_id: str
) -> None:
    """Upsert the instrument reference row for one Bourse Direct order."""
    BrokerInstrument.objects.update_or_create(
        platform=platform,
        broker_instrument_id=broker_instrument_id,
        defaults={
            "name": str(getattr(order, "instrument_name", "") or "")[:255],
            "ticker": str(getattr(order, "ticker", "") or "")[:50],
            "isin": str(getattr(order, "isin", "") or "")[:20],
            "currency": str(getattr(order, "currency", "") or "")[:10],
            "market_name": "",
            "market_mic": str(getattr(order, "mic", "") or "")[:20],
            "market_country": "",
        },
    )


def _sync_boursedirect_transactions(
    account: TradingAccount,
    portfolio: TradingPortfolio,
    full_sync: bool,
    to_date: date | None,
    progress_callback,
    *,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> TransactionSyncResult:
    """Synchronize Bourse Direct executions for one portfolio.

    Args:
        account: Broker account whose credentials are used to authenticate.
        portfolio: Portfolio to sync.
        full_sync: Whether to fetch the whole history (epoch) or resume
            from the latest known record.
        to_date: Inclusive end of the window; defaults to today.
        progress_callback: Optional ``(stage, percent, processed, total)`` hook.

    Returns:
        A :class:`TransactionSyncResult` describing the outcome.
    """
    if full_sync:
        from_date = date(1970, 1, 1)
    else:
        # Incremental window: resume from the latest known record in either
        # ledger (trades or cash movements), or from the epoch when empty.
        latest_trade = TradingTransaction.objects.filter(
            portfolio=portfolio
        ).aggregate(latest=Max("timestamp"))["latest"]
        latest_cash = CashMovementRecord.objects.filter(
            portfolio=portfolio
        ).aggregate(latest=Max("timestamp"))["latest"]
        latest_date = max(
            (stamp for stamp in (latest_trade, latest_cash) if stamp),
            default=None,
        )
        from_date = latest_date.date() if latest_date else date(1970, 1, 1)
    to_date = to_date or timezone.localdate()

    if progress_callback:
        progress_callback("download", 0, 0, 0)
    orders, history, result = asyncio.run(
        _async_fetch_boursedirect_transactions(
            account,
            portfolio,
            from_date,
            to_date,
            challenge_state=challenge_state,
            code=code,
            method=method,
        )
    )
    if orders is None:
        return result
    if progress_callback:
        progress_callback("download", 100, len(orders), len(orders))
    synced_count = _persist_boursedirect_transactions(
        portfolio,
        orders,
        progress_callback=(
            lambda percent, processed, total: progress_callback(
                "transactions", percent, processed, total
            )
            if progress_callback
            else None
        ),
    )
    history_count = _persist_boursedirect_account_history_trades(
        portfolio,
        history,
    )
    synced_count += history_count
    if progress_callback:
        progress_callback("instruments", 100, synced_count, synced_count)
    return TransactionSyncResult(success=True, transactions_synced=synced_count)


async def _async_fetch_boursedirect_orders(
    account: TradingAccount,
    portfolio: TradingPortfolio,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> tuple[list[Any] | None, OrderSyncResult]:
    """Login to Bourse Direct and fetch the orders of one portfolio.

    Returns:
        A ``(orders, result)`` tuple. ``orders`` is None when the fetch
        failed; ``result`` then carries the error or the 2FA challenge.
    """
    from boursedirect_api import BourseDirectClient
    from boursedirect_api.exceptions import BourseDirectError

    client = BourseDirectClient()
    authenticated = False
    try:
        async with client:
            if not challenge_state and await _restore_boursedirect_session(client, account):
                authenticated = True
            elif challenge_state:
                cookies = [
                    cookie
                    for cookie in challenge_state.get("cookies", [])
                    if _is_boursedirect_domain(cookie.get("domain"))
                ]
                if not cookies:
                    return None, OrderSyncResult(
                        success=False,
                        error_message=(
                            "Session Bourse Direct invalide : aucun cookie "
                            "appartenant au domaine boursedirect.fr. "
                            "Relancez la connexion."
                        ),
                    )
                for cookie in cookies:
                    client.session.cookies.set(
                        cookie["name"],
                        cookie["value"],
                        domain=cookie.get("domain"),
                        path=cookie.get("path", "/"),
                    )
                client._username = account.broker_username
                client._two_factor_pending = True
                await client.login_with_2fa(
                    account.broker_username,
                    account.broker_password,
                    code or "",
                    method=method,
                )
                authenticated = True
            else:
                response = await client.login(
                    account.broker_username, account.broker_password
                )
                if response.get("two_factor_required"):
                    active = await client.get_2fa_active_systems()
                    methods = [
                        str(item.get("type", "")).lower()
                        for item in active.get("systems", [])
                        if isinstance(item, dict) and item.get("enabled") is True
                    ]
                    selected_method = next(
                        (
                            candidate
                            for candidate in ("totp", "sms", "email")
                            if candidate in methods
                        ),
                        "totp",
                    )
                    cookies = [
                        {
                            "name": cookie.name,
                            "value": cookie.value,
                            "domain": cookie.domain,
                            "path": cookie.path,
                        }
                        for cookie in client.session.cookies.jar
                    ]
                    return None, OrderSyncResult(
                        success=False,
                        login_result=LoginResult(
                            success=False,
                            requires_2fa=True,
                            two_factor_methods=[selected_method],
                            error_message="Validation à deux facteurs requise.",
                            challenge_state={"cookies": cookies},
                        ),
                    )
                authenticated = True
            await _persist_boursedirect_session(client, account)
            orders = await client.list_transactions(portfolio.broker_portfolio_id)
            return orders, OrderSyncResult(success=True, orders_synced=len(orders))
    except BourseDirectError as exc:
        return None, OrderSyncResult(
            success=False,
            login_result=(
                LoginResult(
                    success=False,
                    requires_2fa=True,
                    two_factor_methods=[method],
                    error_message="Code de validation incorrect, veuillez réessayer.",
                    challenge_state=challenge_state,
                )
                if challenge_state and not authenticated
                else None
            ),
            error_message=(
                "Code de validation incorrect, veuillez réessayer."
                if challenge_state and not authenticated
                else f"Erreur Bourse Direct : {exc}"
            ),
        )
    except Exception as exc:  # noqa: BLE001 - broker/network failures are shown in UI
        logger.exception("Bourse Direct order sync failed")
        return None, OrderSyncResult(
            success=False, error_message=f"Erreur Bourse Direct : {exc}"
        )


async def _fetch_degiro_orders(
    account: TradingAccount,
    session_data: dict[str, Any],
) -> tuple[list[Any], dict[str, Any]]:
    """Fetch the currently open Degiro orders and the exchange dictionary.

    Args:
        account: Trading account whose stored session is injected.
        session_data: Decrypted session payload (int_account, session_id, ...).

    Returns:
        A ``(orders, exchanges)`` tuple. ``exchanges`` is empty when the
        dictionary fetch fails (best-effort metadata).
    """
    client = _build_client(account)
    async with client:
        session = Session(
            int_account=session_data["int_account"],
            session_id=session_data["session_id"],
            username=account.broker_username,
            device_id=session_data.get("device_id", ""),
            user_tokens=session_data.get("user_tokens", []),
        )
        client.set_session(session)
        orders = await client.get_open_orders(with_product_info=True)
        try:
            exchanges = await client.get_exchanges()
        except DegiroError:
            # Exchange names are best-effort metadata; a dictionary failure
            # must not fail the whole order sync.
            logger.exception("Degiro exchange dictionary fetch failed")
            exchanges = {}
    return orders, exchanges


def _persist_degiro_orders(
    portfolio: TradingPortfolio,
    orders: list[Any],
    exchanges: dict[str, Any],
) -> int:
    """Upsert Degiro open orders into BrokerOrder rows.

    The Degiro orders section only lists orders that are currently open, so
    any stored order missing from the snapshot is deleted (executed or
    cancelled elsewhere).

    Args:
        portfolio: Portfolio the orders belong to.
        orders: Connector ``Order`` objects (with ``product_info`` attached).
        exchanges: Exchange dictionary keyed by Degiro exchange id.

    Returns:
        Number of orders synchronized.
    """
    synced = 0
    snapshot_ids: set[str] = set()
    with transaction.atomic():
        for order in orders:
            broker_order_id = str(getattr(order, "id", "") or "")
            if not broker_order_id:
                continue
            snapshot_ids.add(broker_order_id)
            product = getattr(order, "product_info", None)
            exchange_id = str(getattr(product, "exchange_id", "") or "")
            exchange = exchanges.get(exchange_id)
            mic = str(getattr(exchange, "mic_code", "") or "") if exchange else ""
            side = (
                BrokerOrder.Side.SELL
                if str(getattr(order, "buysell", "")) == "S"
                else BrokerOrder.Side.BUY
            )
            BrokerOrder.objects.update_or_create(
                portfolio=portfolio,
                broker_order_id=broker_order_id,
                defaults={
                    "side": side,
                    "order_type": str(getattr(order, "order_type", "") or "")[:20],
                    "status": "open",
                    "is_open": True,
                    "instrument_name": str(
                        getattr(product, "name", "") or ""
                    )[:255],
                    "ticker": str(getattr(product, "symbol", "") or "")[:50],
                    "isin": str(getattr(product, "isin", "") or "")[:20],
                    "currency": str(getattr(order, "currency", "") or "")[:10],
                    "mic": mic[:20],
                    "quantity_asked": _decimal_or_none(getattr(order, "size", None)),
                    "limit_price": _decimal_or_none(getattr(order, "price", None)),
                    "stop_price": _decimal_or_none(
                        getattr(order, "stop_price", None)
                    ),
                    "creation_date": _parse_degiro_datetime(
                        getattr(order, "date", None)
                    ),
                    "is_cancellable": bool(
                        getattr(order, "is_deletable", False)
                    ),
                },
            )
            synced += 1
        BrokerOrder.objects.filter(portfolio=portfolio).exclude(
            broker_order_id__in=snapshot_ids
        ).delete()
    return synced


def sync_orders(
    account: TradingAccount,
    *,
    portfolio: TradingPortfolio | None = None,
    progress_callback=None,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> OrderSyncResult:
    """Synchronize the orders of one portfolio from the broker.

    Args:
        account: Broker account whose credentials are used to authenticate.
        portfolio: Portfolio to sync; defaults to the first active portfolio.
        progress_callback: Optional ``(stage, percent, processed, total)`` hook.

    Returns:
        An :class:`OrderSyncResult` describing the outcome.
    """
    if account.platform not in (
        SupportedPlatform.DEGIRO.code,
        SupportedPlatform.BOURSE_DIRECT.code,
    ):
        return OrderSyncResult(
            success=False,
            error_message=(
                f"Le connecteur {account.platform_name} ne prend pas encore "
                "en charge la synchronisation des ordres."
            ),
        )
    portfolio = portfolio or account.portfolios.filter(is_active=True).first()
    if portfolio is None:
        return OrderSyncResult(
            success=False,
            error_message=(
                "Aucun portefeuille découvert pour ce compte. "
                "Lancez la découverte des portefeuilles du broker."
            ),
        )
    if portfolio.account_id != account.pk:
        return OrderSyncResult(
            success=False, error_message="Le portefeuille ne correspond pas au compte."
        )

    if account.platform == SupportedPlatform.DEGIRO.code:
        try:
            fetched = _fetch_with_auto_login(
                account, lambda session: _fetch_degiro_orders(account, session)
            )
        except DegiroError as exc:
            logger.exception("Degiro order sync error")
            return OrderSyncResult(
                success=False, error_message=f"Erreur Degiro: {exc}"
            )
        except httpx.HTTPError as exc:
            logger.exception("Degiro network error during order sync")
            return OrderSyncResult(
                success=False, error_message=_network_error_message(exc)
            )
        if isinstance(fetched, LoginResult):
            return OrderSyncResult(
                success=False,
                error_message=fetched.error_message,
                login_result=fetched,
            )
        orders, exchanges = fetched
        if progress_callback:
            progress_callback("download", 100, len(orders), len(orders))
        synced_count = _persist_degiro_orders(portfolio, orders, exchanges)
        if progress_callback:
            progress_callback("orders", 100, synced_count, synced_count)
        return OrderSyncResult(success=True, orders_synced=synced_count)

    orders, result = asyncio.run(
        _async_fetch_boursedirect_orders(
            account,
            portfolio,
            challenge_state=challenge_state,
            code=code,
            method=method,
        )
    )
    if orders is None:
        return result
    if progress_callback:
        progress_callback("download", 100, len(orders), len(orders))
    synced_count = _persist_orders(portfolio, orders)
    if progress_callback:
        progress_callback("orders", 100, synced_count, synced_count)
    return OrderSyncResult(success=True, orders_synced=synced_count)


async def _async_fetch_boursedirect_positions(
    account: TradingAccount,
    portfolio: TradingPortfolio,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> tuple[list[Any] | None, SyncResult]:
    """Login to Bourse Direct and fetch the positions of one portfolio.

    Returns:
        A ``(positions, result)`` tuple. ``positions`` is None when the
        fetch failed; ``result`` then carries the error or the 2FA
        challenge.
    """
    from boursedirect_api import BourseDirectClient
    from boursedirect_api.exceptions import BourseDirectError

    client = BourseDirectClient()
    authenticated = False
    try:
        async with client:
            if not challenge_state and await _restore_boursedirect_session(client, account):
                authenticated = True
            elif challenge_state:
                cookies = [
                    cookie
                    for cookie in challenge_state.get("cookies", [])
                    if _is_boursedirect_domain(cookie.get("domain"))
                ]
                if not cookies:
                    return None, SyncResult(
                        success=False,
                        error_message=(
                            "Session Bourse Direct invalide : aucun cookie "
                            "appartenant au domaine boursedirect.fr. "
                            "Relancez la connexion."
                        ),
                    )
                for cookie in cookies:
                    client.session.cookies.set(
                        cookie["name"],
                        cookie["value"],
                        domain=cookie.get("domain"),
                        path=cookie.get("path", "/"),
                    )
                client._username = account.broker_username
                client._two_factor_pending = True
                await client.login_with_2fa(
                    account.broker_username,
                    account.broker_password,
                    code or "",
                    method=method,
                )
                authenticated = True
            else:
                response = await client.login(
                    account.broker_username, account.broker_password
                )
                if response.get("two_factor_required"):
                    active = await client.get_2fa_active_systems()
                    methods = [
                        str(item.get("type", "")).lower()
                        for item in active.get("systems", [])
                        if isinstance(item, dict) and item.get("enabled") is True
                    ]
                    selected_method = next(
                        (
                            candidate
                            for candidate in ("totp", "sms", "email")
                            if candidate in methods
                        ),
                        "totp",
                    )
                    cookies = [
                        {
                            "name": cookie.name,
                            "value": cookie.value,
                            "domain": cookie.domain,
                            "path": cookie.path,
                        }
                        for cookie in client.session.cookies.jar
                    ]
                    return None, SyncResult(
                        success=False,
                        login_result=LoginResult(
                            success=False,
                            requires_2fa=True,
                            two_factor_methods=[selected_method],
                            error_message="Validation à deux facteurs requise.",
                            challenge_state={"cookies": cookies},
                        ),
                    )
                authenticated = True
            await _persist_boursedirect_session(client, account)
            positions = await client.list_positions(portfolio.broker_portfolio_id)
            return positions, SyncResult(
                success=True, positions_synced=len(positions)
            )
    except BourseDirectError as exc:
        return None, SyncResult(
            success=False,
            login_result=(
                LoginResult(
                    success=False,
                    requires_2fa=True,
                    two_factor_methods=[method],
                    error_message="Code de validation incorrect, veuillez réessayer.",
                    challenge_state=challenge_state,
                )
                if challenge_state and not authenticated
                else None
            ),
            error_message=(
                "Code de validation incorrect, veuillez réessayer."
                if challenge_state and not authenticated
                else f"Erreur Bourse Direct : {exc}"
            ),
        )
    except Exception as exc:  # noqa: BLE001 - broker/network failures are shown in UI
        logger.exception("Bourse Direct positions sync failed")
        return None, SyncResult(
            success=False, error_message=f"Erreur Bourse Direct : {exc}"
        )


def _persist_boursedirect_positions(portfolio: TradingPortfolio, positions: list[Any]) -> int:
    """Upsert connector positions into Position rows.

    Positions with a zero quantity or without any identifier are skipped;
    positions no longer returned by the broker are deleted.

    Args:
        portfolio: Portfolio the positions belong to.
        positions: Connector ``Position`` objects.

    Returns:
        Number of positions persisted.
    """
    existing_ids: set[str] = set()
    with transaction.atomic():
        for position in positions:
            quantity = _decimal_or_none(getattr(position, "quantity", None))
            if not quantity:
                continue
            broker_id = str(getattr(position, "instrument_id", "") or "")
            if not broker_id:
                broker_id = "-".join(
                    str(part)
                    for part in (
                        getattr(position, "isin", None),
                        getattr(position, "market", None),
                        getattr(position, "currency", None),
                    )
                    if part
                )
            if not broker_id:
                continue
            existing_ids.add(broker_id)
            Position.objects.update_or_create(
                portfolio=portfolio,
                broker_position_id=broker_id[:100],
                defaults={
                    "instrument_id": str(
                        getattr(position, "instrument_id", "") or ""
                    )[:100],
                    "name": str(getattr(position, "name", "") or "")[:255],
                    "ticker": str(getattr(position, "ticker", "") or "")[:50],
                    "isin": str(getattr(position, "isin", "") or "")[:20],
                    "market": str(getattr(position, "market", "") or "")[:50],
                    "currency": str(getattr(position, "currency", "") or "EUR")[:10],
                    "quantity": quantity,
                    "current_price": _decimal_or_none(
                        getattr(position, "current_price", None)
                    ),
                    "market_value": _decimal_or_none(
                        getattr(position, "valuation", None)
                    ),
                    "average_cost": _decimal_or_none(
                        getattr(position, "pru", None)
                    ),
                    "unrealized_pl": _decimal_or_none(
                        getattr(position, "gain_loss", None)
                    ),
                    "unrealized_pl_percent": _decimal_or_none(
                        getattr(position, "gain_loss_percent", None)
                    ),
                    "weight_percent": _decimal_or_none(
                        getattr(position, "weight", None)
                    ),
                },
            )
        Position.objects.filter(portfolio=portfolio).exclude(
            broker_position_id__in=existing_ids
        ).delete()
    return len(existing_ids)


def sync_boursedirect_positions(
    account: TradingAccount,
    *,
    portfolio: TradingPortfolio | None = None,
    progress_callback=None,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> SyncResult:
    """Synchronize the positions of one portfolio from Bourse Direct.

    Args:
        account: Broker account whose credentials are used to authenticate.
        portfolio: Portfolio to sync; defaults to the first active portfolio.
        progress_callback: Optional ``(stage, percent, processed, total)`` hook.

    Returns:
        A :class:`SyncResult` describing the outcome.
    """
    if account.platform != SupportedPlatform.BOURSE_DIRECT.code:
        return SyncResult(
            success=False,
            error_message=(
                f"Le connecteur {account.platform_name} ne prend pas encore "
                "en charge la synchronisation des positions."
            ),
        )
    portfolio = portfolio or account.portfolios.filter(is_active=True).first()
    if portfolio is None:
        return SyncResult(
            success=False,
            error_message=(
                "Aucun portefeuille découvert pour ce compte. "
                "Lancez la découverte des portefeuilles du broker."
            ),
        )
    if portfolio.account_id != account.pk:
        return SyncResult(
            success=False, error_message="Le portefeuille ne correspond pas au compte."
        )

    if progress_callback:
        progress_callback("positions", 0, 0, 0)
    positions, result = asyncio.run(
        _async_fetch_boursedirect_positions(
            account,
            portfolio,
            challenge_state=challenge_state,
            code=code,
            method=method,
        )
    )
    if positions is None:
        return result
    if progress_callback:
        progress_callback("positions", 100, len(positions), len(positions))
    synced_count = _persist_boursedirect_positions(portfolio, positions)
    snapshot_at = timezone.now()
    account.portfolio_snapshot_at = snapshot_at
    account.last_sync_at = snapshot_at
    account.save(
        update_fields=["last_sync_at", "portfolio_snapshot_at", "updated_at"]
    )
    portfolio.last_sync_at = snapshot_at
    portfolio.save(update_fields=["last_sync_at", "updated_at"])
    if progress_callback:
        progress_callback("positions", 100, synced_count, synced_count)
    return SyncResult(success=True, positions_synced=synced_count)


def _derive_boursedirect_currency(broker_portfolio_id: str) -> str:
    """Derive the cash currency from a Bourse Direct portfolio identifier.

    Bourse Direct portfolio ids end with their currency code, e.g.
    ``508TI00012345678EUR`` -> ``EUR``. When the suffix is not three
    uppercase letters, fall back to the ``TOTAL`` key: the connector only
    exposes an aggregate balance, never a per-currency breakdown.
    """
    match = re.search(r"([A-Z]{3})$", broker_portfolio_id or "")
    return match.group(1) if match else "TOTAL"


async def _async_fetch_boursedirect_balance(
    account: TradingAccount,
    portfolio: TradingPortfolio,
    *,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> tuple[Any, list[Any], SyncResult]:
    """Login to Bourse Direct and fetch balance and account history.

    Returns:
        A ``(balance, movements, result)`` tuple. ``balance`` is None when the fetch
        failed; ``result`` then carries the error or the 2FA challenge.
    """
    from boursedirect_api import BourseDirectClient
    from boursedirect_api.exceptions import BourseDirectError

    client = BourseDirectClient()
    authenticated = False
    try:
        async with client:
            if not challenge_state and await _restore_boursedirect_session(client, account):
                authenticated = True
            elif challenge_state:
                cookies = [
                    cookie
                    for cookie in challenge_state.get("cookies", [])
                    if _is_boursedirect_domain(cookie.get("domain"))
                ]
                if not cookies:
                    return None, [], SyncResult(
                        success=False,
                        error_message=(
                            "Session Bourse Direct invalide : aucun cookie "
                            "appartenant au domaine boursedirect.fr. "
                            "Relancez la connexion."
                        ),
                    )
                for cookie in cookies:
                    client.session.cookies.set(
                        cookie["name"],
                        cookie["value"],
                        domain=cookie.get("domain"),
                        path=cookie.get("path", "/"),
                    )
                client._username = account.broker_username
                client._two_factor_pending = True
                await client.login_with_2fa(
                    account.broker_username,
                    account.broker_password,
                    code or "",
                    method=method,
                )
                authenticated = True
            else:
                response = await client.login(
                    account.broker_username, account.broker_password
                )
                if response.get("two_factor_required"):
                    active = await client.get_2fa_active_systems()
                    methods = [
                        str(item.get("type", "")).lower()
                        for item in active.get("systems", [])
                        if isinstance(item, dict) and item.get("enabled") is True
                    ]
                    selected_method = next(
                        (
                            candidate
                            for candidate in ("totp", "sms", "email")
                            if candidate in methods
                        ),
                        "totp",
                    )
                    cookies = [
                        {
                            "name": cookie.name,
                            "value": cookie.value,
                            "domain": cookie.domain,
                            "path": cookie.path,
                        }
                        for cookie in client.session.cookies.jar
                    ]
                    return None, [], SyncResult(
                        success=False,
                        login_result=LoginResult(
                            success=False,
                            requires_2fa=True,
                            two_factor_methods=[selected_method],
                            error_message="Validation à deux facteurs requise.",
                            challenge_state={"cookies": cookies},
                        ),
                    )
                authenticated = True
            await _persist_boursedirect_session(client, account)
            balance = await client.get_balance(portfolio.broker_portfolio_id)
            if balance is None:
                return None, [], SyncResult(
                    success=False,
                    error_message=(
                        "Le broker n'a renvoyé aucun solde pour ce portefeuille."
                    ),
                )
            movements = await client.get_cash_movements(
                portfolio.broker_portfolio_id
            )
            return balance, movements, SyncResult(success=True)
    except BourseDirectError as exc:
        return None, [], SyncResult(
            success=False,
            login_result=(
                LoginResult(
                    success=False,
                    requires_2fa=True,
                    two_factor_methods=[method],
                    error_message="Code de validation incorrect, veuillez réessayer.",
                    challenge_state=challenge_state,
                )
                if challenge_state and not authenticated
                else None
            ),
            error_message=(
                "Code de validation incorrect, veuillez réessayer."
                if challenge_state and not authenticated
                else f"Erreur Bourse Direct : {exc}"
            ),
        )
    except Exception as exc:  # noqa: BLE001 - broker/network failures are shown in UI
        logger.exception("Bourse Direct balance fetch failed")
        return None, [], SyncResult(
            success=False, error_message=f"Erreur Bourse Direct : {exc}"
        )


def _persist_boursedirect_cash_movements(
    portfolio: TradingPortfolio,
    movements: list[Any],
    base_currency: str,
) -> int:
    """Persist Bourse Direct account-history rows into the cash ledger."""

    kind_map = {
        "DIVIDEND": CashMovementRecord.Kind.DIVIDEND,
        "DIVIDEND_TAX": CashMovementRecord.Kind.DIVIDEND_TAX,
        "CASHIN": CashMovementRecord.Kind.CASHIN,
        "CASHOUT": CashMovementRecord.Kind.CASHOUT,
        "FEE": CashMovementRecord.Kind.FEE,
        "INTEREST": CashMovementRecord.Kind.INTEREST,
        "FX": CashMovementRecord.Kind.FX,
        "UNKNOWN": CashMovementRecord.Kind.UNKNOWN,
    }
    synced_count = 0
    with transaction.atomic():
        for movement in movements:
            kind_value = getattr(getattr(movement, "kind", None), "value", None)
            kind_value = str(kind_value or getattr(movement, "kind", "UNKNOWN"))
            if kind_value == "TRADE":
                continue
            record_kind = kind_map.get(kind_value, CashMovementRecord.Kind.UNKNOWN)
            amount = getattr(movement, "amount", None)
            if amount is None:
                continue
            operation_date = getattr(movement, "operation_date", None)
            if not isinstance(operation_date, date):
                continue
            timestamp = timezone.make_aware(
                datetime.combine(operation_date, datetime.min.time()),
                timezone.get_current_timezone(),
            )
            assignment_date = getattr(movement, "assignment_date", None)
            label = str(getattr(movement, "label", "") or "")
            operation = str(getattr(movement, "operation", "") or "")
            description_parts = [part for part in (label, operation) if part]
            if isinstance(assignment_date, date) and assignment_date != operation_date:
                description_parts.append(
                    f"affectation {assignment_date.strftime('%d/%m/%Y')}"
                )
            defaults = {
                "timestamp": timestamp,
                "kind": record_kind,
                "description": " | ".join(description_parts)[:500],
                "currency": base_currency,
                "amount": Decimal(str(amount)),
                "amount_in_base": Decimal(str(amount)),
                "base_currency": base_currency,
            }
            CashMovementRecord.objects.update_or_create(
                portfolio=portfolio,
                broker_movement_id=str(movement.broker_movement_id),
                defaults=defaults,
            )
            synced_count += 1
    return synced_count


async def _async_fetch_boursedirect_account_data(
    account: TradingAccount,
    portfolios: list[TradingPortfolio],
    sync_windows: dict[int, date],
    to_date: date,
    *,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> tuple[list[tuple[TradingPortfolio, Any, list[Any]]], BourseDirectAccountSyncResult]:
    """Fetch one account snapshot per portfolio using sequential WebSockets."""

    from boursedirect_api import BourseDirectClient
    from boursedirect_api.exceptions import BourseDirectError

    client = BourseDirectClient()
    authenticated = False
    try:
        async with client:
            if not challenge_state and await _restore_boursedirect_session(client, account):
                authenticated = True
            elif challenge_state:
                cookies = [
                    cookie
                    for cookie in challenge_state.get("cookies", [])
                    if _is_boursedirect_domain(cookie.get("domain"))
                ]
                if not cookies:
                    return [], BourseDirectAccountSyncResult(
                        success=False,
                        error_message="Session Bourse Direct invalide : aucun cookie valide.",
                    )
                for cookie in cookies:
                    client.session.cookies.set(
                        cookie["name"],
                        cookie["value"],
                        domain=cookie.get("domain"),
                        path=cookie.get("path", "/"),
                    )
                client._username = account.broker_username
                client._two_factor_pending = True
                await client.login_with_2fa(
                    account.broker_username,
                    account.broker_password,
                    code or "",
                    method=method,
                )
                authenticated = True
            else:
                response = await client.login(
                    account.broker_username, account.broker_password
                )
                if response.get("two_factor_required"):
                    active = await client.get_2fa_active_systems()
                    methods = [
                        str(item.get("type", "")).lower()
                        for item in active.get("systems", [])
                        if isinstance(item, dict) and item.get("enabled") is True
                    ]
                    selected_method = next(
                        (
                            candidate
                            for candidate in ("totp", "sms", "email")
                            if candidate in methods
                        ),
                        "totp",
                    )
                    cookies = [
                        {
                            "name": cookie.name,
                            "value": cookie.value,
                            "domain": cookie.domain,
                            "path": cookie.path,
                        }
                        for cookie in client.session.cookies.jar
                    ]
                    return [], BourseDirectAccountSyncResult(
                        success=False,
                        login_result=LoginResult(
                            success=False,
                            requires_2fa=True,
                            two_factor_methods=[selected_method],
                            error_message="Validation à deux facteurs requise.",
                            challenge_state={"cookies": cookies},
                        ),
                    )
                authenticated = True

            await _persist_boursedirect_session(client, account)
            data: list[tuple[TradingPortfolio, Any, list[Any]]] = []
            for portfolio in portfolios:
                from_date = sync_windows.get(portfolio.pk, date(1970, 1, 1))

                snapshot = await client.collect_portfolio_snapshot(
                    portfolio.broker_portfolio_id,
                    from_date=from_date,
                    to_date=to_date,
                    settle_seconds=5.0,
                    max_seconds=20.0,
                )
                history = await client.get_cash_movements(
                    portfolio.broker_portfolio_id,
                    from_date=from_date,
                    to_date=to_date,
                )
                data.append((portfolio, snapshot, history))
            return data, BourseDirectAccountSyncResult(success=True)
    except BourseDirectError as exc:
        return [], BourseDirectAccountSyncResult(
            success=False,
            login_result=(
                LoginResult(
                    success=False,
                    requires_2fa=True,
                    two_factor_methods=[method],
                    error_message="Code de validation incorrect, veuillez réessayer.",
                    challenge_state=challenge_state,
                )
                if challenge_state and not authenticated
                else None
            ),
            error_message=(
                "Code de validation incorrect, veuillez réessayer."
                if challenge_state and not authenticated
                else f"Erreur Bourse Direct : {exc}"
            ),
        )
    except Exception as exc:  # noqa: BLE001 - broker/network failures are shown in UI
        logger.exception("Bourse Direct account sync failed")
        return [], BourseDirectAccountSyncResult(
            success=False,
            error_message=f"Erreur Bourse Direct : {exc}",
        )


def sync_boursedirect_account(
    account: TradingAccount,
    *,
    full_sync: bool,
    to_date: date | None = None,
    progress_callback=None,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> BourseDirectAccountSyncResult:
    """Synchronize every active Bourse Direct portfolio with sequential I/O."""

    portfolios = list(account.portfolios.filter(is_active=True).order_by("pk"))
    if not portfolios:
        return BourseDirectAccountSyncResult(
            success=False,
            error_message="Aucun portefeuille actif trouvé pour ce compte.",
        )

    to_date = to_date or timezone.localdate()
    sync_windows: dict[int, date] = {}
    for portfolio in portfolios:
        if full_sync:
            sync_windows[portfolio.pk] = date(1970, 1, 1)
            continue
        latest_trade = TradingTransaction.objects.filter(
            portfolio=portfolio
        ).aggregate(latest=Max("timestamp"))["latest"]
        latest_cash = CashMovementRecord.objects.filter(
            portfolio=portfolio
        ).aggregate(latest=Max("timestamp"))["latest"]
        latest = max(
            (stamp for stamp in (latest_trade, latest_cash) if stamp),
            default=None,
        )
        sync_windows[portfolio.pk] = latest.date() if latest else date(1970, 1, 1)

    data, result = asyncio.run(
        _async_fetch_boursedirect_account_data(
            account,
            portfolios,
            sync_windows,
            to_date,
            challenge_state=challenge_state,
            code=code,
            method=method,
        )
    )
    if not result.success:
        return result

    positions_synced = 0
    transactions_synced = 0
    orders_synced = 0
    cash_balances: dict[str, dict[str, Any]] = {}
    snapshot_at = timezone.now()

    for portfolio, snapshot, history in data:
        positions_synced += _persist_boursedirect_positions(
            portfolio, snapshot.positions
        )
        orders_synced += _persist_orders(portfolio, snapshot.orders)
        transactions_synced += _persist_boursedirect_transactions(
            portfolio, snapshot.orders
        )
        transactions_synced += _persist_boursedirect_account_history_trades(
            portfolio, history
        )

        balance = snapshot.balance
        portfolio_cash_balances: dict[str, dict[str, Any]] = {}
        if balance is not None:
            currency = _derive_boursedirect_currency(portfolio.broker_portfolio_id)
            cash_valuation = balance.cash_valuation
            portfolio_cash_balances[currency] = {
                "total": float(cash_valuation) if cash_valuation is not None else None,
                "flatex_cash": (
                    float(cash_valuation) if cash_valuation is not None else None
                ),
                "unsettled_cash": None,
            }
            cash_balances[currency] = portfolio_cash_balances[currency]

        base_currency = _derive_boursedirect_currency(portfolio.broker_portfolio_id)
        _persist_boursedirect_cash_movements(
            portfolio,
            history,
            base_currency if base_currency != "TOTAL" else "EUR",
        )
        portfolio.cash_balances = portfolio_cash_balances
        portfolio.last_sync_at = snapshot_at
        portfolio.save(update_fields=["cash_balances", "last_sync_at", "updated_at"])

    account.cash_balances = cash_balances
    account.portfolio_snapshot_at = snapshot_at
    account.last_sync_at = snapshot_at
    account.save(
        update_fields=[
            "last_sync_at",
            "portfolio_snapshot_at",
            "cash_balances",
            "updated_at",
        ]
    )
    if progress_callback:
        progress_callback("done", 100, transactions_synced, transactions_synced)

    return BourseDirectAccountSyncResult(
        success=True,
        positions_synced=positions_synced,
        transactions_synced=transactions_synced,
        orders_synced=orders_synced,
    )


def sync_boursedirect_cash(
    account: TradingAccount,
    *,
    portfolio: TradingPortfolio | None = None,
    progress_callback=None,
    challenge_state: dict[str, Any] | None = None,
    code: str | None = None,
    method: str = "totp",
) -> SyncResult:
    """Store Bourse Direct balance and visible account-history movements.

    The legacy account-history page supplies operations for the broker's
    visible window (currently expected to cover about 23 months). Trading
    rows are excluded from the cash ledger. The aggregate balance is still
    stored under the currency derived from the portfolio id suffix.

    Args:
        account: Broker account whose credentials are used to authenticate.
        portfolio: Portfolio to sync; defaults to the first active portfolio.
        progress_callback: Optional ``(stage, percent, processed, total)`` hook.

    Returns:
        A :class:`SyncResult` describing the outcome.
    """
    if account.platform != SupportedPlatform.BOURSE_DIRECT.code:
        return SyncResult(
            success=False,
            error_message=(
                f"Le connecteur {account.platform_name} ne prend pas encore "
                "en charge la synchronisation du cash."
            ),
        )
    portfolio = portfolio or account.portfolios.filter(is_active=True).first()
    if portfolio is None:
        return SyncResult(
            success=False,
            error_message=(
                "Aucun portefeuille découvert pour ce compte. "
                "Lancez la découverte des portefeuilles du broker."
            ),
        )
    if portfolio.account_id != account.pk:
        return SyncResult(
            success=False, error_message="Le portefeuille ne correspond pas au compte."
        )

    if progress_callback:
        progress_callback("cash", 0, 0, 0)
    balance, movements, result = asyncio.run(
        _async_fetch_boursedirect_balance(
            account,
            portfolio,
            challenge_state=challenge_state,
            code=code,
            method=method,
        )
    )
    if balance is None:
        return result

    currency = _derive_boursedirect_currency(portfolio.broker_portfolio_id)
    base_currency = currency if currency != "TOTAL" else "EUR"
    _persist_boursedirect_cash_movements(
        portfolio,
        movements,
        base_currency,
    )
    cash_valuation = balance.cash_valuation
    portfolio.cash_balances = {
        currency: {
            "total": float(cash_valuation) if cash_valuation is not None else None,
            "flatex_cash": (
                float(cash_valuation) if cash_valuation is not None else None
            ),
            "unsettled_cash": None,
        }
    }
    snapshot_at = timezone.now()
    account.last_sync_at = snapshot_at
    account.cash_balances = portfolio.cash_balances
    account.save(update_fields=["last_sync_at", "cash_balances", "updated_at"])
    portfolio.save(update_fields=["cash_balances", "updated_at"])
    if progress_callback:
        progress_callback("cash", 100, 1, 1)
    return SyncResult(success=True)
