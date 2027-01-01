"""Small in-process worker for account synchronization jobs."""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor

from django.db import close_old_connections
from django.utils import timezone

from setup_platforms import SupportedPlatform

from .broker_service import (
    OrderSyncResult,
    SyncResult,
    TransactionSyncResult,
    sync_boursedirect_cash,
    sync_orders,
    sync_positions,
    sync_transactions,
)
from .models import TradingAccountSyncJob

logger = logging.getLogger(__name__)
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="trading-sync")

# Libellés affichés pour chaque étape signalée par la couche service.
_STAGE_MESSAGES = {
    "positions": "Récupération des positions",
    "download": "Téléchargement des ordres et transactions du broker",
    "transactions": "Transactions traitées",
    "cash_movements": "Mouvements de cash traités",
    "instruments": "Instruments mis à jour",
    "orders": "Ordres traités",
    "cash": "Cash mis à jour",
}


def enqueue_sync_job(job_id: int) -> None:
    """Queue a persisted job without blocking the request that created it."""
    _EXECUTOR.submit(_run_sync_job, job_id)


def _make_progress_reporter(job: TradingAccountSyncJob):
    """Build a callback persisting stage/progress updates on the sync job."""
    def report_progress(stage: str, percent: int, processed: int, total: int) -> None:
        job.stage = stage
        job.progress_percent = percent
        job.progress_message = _STAGE_MESSAGES.get(
            stage, "Synchronisation en cours…"
        )
        if total:
            job.progress_message = (
                f"{job.progress_message} {processed}/{total} · {percent}%"
            )
        job.save(update_fields=[
            "stage", "progress_percent", "progress_message", "updated_at",
        ])
    return report_progress


def _run_sync_job(job_id: int) -> None:
    close_old_connections()
    try:
        job = TradingAccountSyncJob.objects.select_related("account").get(pk=job_id)
        if job.status not in {
            TradingAccountSyncJob.Status.QUEUED,
            TradingAccountSyncJob.Status.RUNNING,
            # A job resumed after a broker validation challenge is re-queued
            # from AWAITING_AUTH; skipping it would leave the UI stuck.
            TradingAccountSyncJob.Status.AWAITING_AUTH,
        }:
            return

        job.status = TradingAccountSyncJob.Status.RUNNING
        job.stage = TradingAccountSyncJob.Stage.CONNECT
        job.progress_message = "Connexion au broker et récupération des données…"
        job.error_message = ""
        job.save(update_fields=[
            "status", "stage", "progress_message", "error_message", "updated_at",
        ])

        # A job resumed after a Bourse Direct validation challenge carries the
        # challenge state, the submitted code and the method on the job itself:
        # forward them to the BD sync functions so the code reaches the
        # validate-totp endpoint. Degiro resumes through login_to_broker in the
        # view instead, so its sync calls stay unchanged.
        challenge_kwargs: dict = {}
        resumed_from_challenge = False
        if job.account.platform == SupportedPlatform.BOURSE_DIRECT.code:
            try:
                challenge_state = json.loads(job.challenge_state)
            except (ValueError, TypeError):
                challenge_state = None
            if isinstance(challenge_state, dict) and challenge_state:
                challenge_kwargs = {
                    "challenge_state": challenge_state,
                    "code": job.pending_auth_code or "",
                    "method": job.challenge_method or "totp",
                }
                resumed_from_challenge = True

        if job.kind == TradingAccountSyncJob.Kind.POSITIONS:
            job.stage = TradingAccountSyncJob.Stage.POSITIONS
            job.progress_message = "Récupération des positions…"
            job.save(update_fields=["stage", "progress_message", "updated_at"])
            result = sync_positions(
                job.account,
                progress_callback=_make_progress_reporter(job),
                **challenge_kwargs,
            )
            count_field = "positions_synced"
            result_count = result.positions_synced
        elif job.kind == TradingAccountSyncJob.Kind.ORDER:
            job.stage = TradingAccountSyncJob.Stage.DOWNLOAD
            job.progress_message = "Récupération des ordres en cours…"
            job.save(update_fields=["stage", "progress_message", "updated_at"])
            result = sync_orders(
                job.account,
                progress_callback=_make_progress_reporter(job),
                **challenge_kwargs,
            )
            count_field = "orders_synced"
            result_count = result.orders_synced
        else:
            # A full or incremental account sync must refresh the live portfolio
            # first, then bring the ledger up to that snapshot's date.
            job.stage = TradingAccountSyncJob.Stage.POSITIONS
            job.progress_message = "Récupération des positions…"
            job.save(update_fields=["stage", "progress_message", "updated_at"])
            portfolio_result = sync_positions(
                job.account,
                sync_ledger=False,
                progress_callback=_make_progress_reporter(job),
                **challenge_kwargs,
            )
            if not portfolio_result.success:
                result = portfolio_result
            else:
                # Le code de validation est à usage unique : la reprise 2FA
                # l'a consommé. Les appels suivants doivent reprendre via la
                # session sauvegardée (persistée par la reprise réussie), pas
                # retransmettre le même code (403 sur validate-totp).
                challenge_kwargs = {}
                result = sync_transactions(
                    job.account,
                    full_sync=(job.kind == TradingAccountSyncJob.Kind.TRANSACTIONS_FULL),
                    to_date=job.account.portfolio_snapshot_at.date(),
                    progress_callback=_make_progress_reporter(job),
                    **challenge_kwargs,
                )
            if result.success and (
                job.account.platform == SupportedPlatform.BOURSE_DIRECT.code
            ):
                # Bourse Direct has no dedicated orders/positions buttons: the
                # transaction sync is the single entry point and must chain the
                # remaining steps (open orders, then aggregate cash balance).
                # Orders and cash are best-effort: a failure is logged and the
                # job still succeeds, because transactions and positions — the
                # correlated core data — are already persisted.
                orders_result = sync_orders(
                    job.account,
                    progress_callback=_make_progress_reporter(job),
                    **challenge_kwargs,
                )
                if orders_result.success:
                    job.orders_synced = orders_result.orders_synced
                    job.save(update_fields=["orders_synced", "updated_at"])
                else:
                    logger.warning(
                        "Bourse Direct orders step failed for job %s: %s",
                        job.pk,
                        orders_result.error_message,
                    )
                cash_result = sync_boursedirect_cash(
                    job.account,
                    progress_callback=_make_progress_reporter(job),
                    **challenge_kwargs,
                )
                if not cash_result.success:
                    logger.warning(
                        "Bourse Direct cash step failed for job %s: %s",
                        job.pk,
                        cash_result.error_message,
                    )
            count_field = "transactions_synced"
            result_count = getattr(result, "transactions_synced", 0)

        if result.login_result and (
            result.login_result.requires_2fa or result.login_result.requires_captcha
        ):
            login_result = result.login_result
            job.status = TradingAccountSyncJob.Status.AWAITING_AUTH
            job.progress_message = "Le broker demande une validation supplémentaire."
            job.auth_error = login_result.error_message or ""
            job.challenge_method = (
                "captcha" if login_result.requires_captcha
                else (login_result.two_factor_methods or [""])[0]
            )
            job.challenge_state = json.dumps(login_result.challenge_state or {})
            job.captcha_site_key = login_result.captcha_site_key or ""
            job.captcha_image_data = login_result.captcha_image_data or ""
            job.save(update_fields=[
                "status", "progress_message", "auth_error", "challenge_method",
                "_challenge_state", "captcha_site_key", "captcha_image_data", "updated_at",
            ])
            return

        if result.success:
            # Le code de validation a été consommé : ne pas le laisser sur
            # le job (jamais de code en clair en base après usage). Le défi
            # est également consommé : sans clearing, une synchro suivante
            # le retransmettrait aux fonctions BD au lieu d'une reprise
            # propre via session restaurée ou nouvelle connexion.
            if resumed_from_challenge:
                job.pending_auth_code = ''
                job.challenge_state = ''
            setattr(job, count_field, result_count)
            job.status = TradingAccountSyncJob.Status.SUCCEEDED
            job.stage = TradingAccountSyncJob.Stage.DONE
            job.progress_message = "Synchronisation terminée."
            job.progress_percent = 100
            job.finished_at = timezone.now()
        else:
            job.status = TradingAccountSyncJob.Status.FAILED
            job.progress_message = "La synchronisation a échoué."
            job.error_message = result.error_message or "Erreur inconnue pendant la synchronisation."
            job.finished_at = timezone.now()
        save_fields = [
            "status", "stage", "progress_message", "progress_percent", "error_message",
            count_field, "finished_at", "updated_at",
        ]
        if resumed_from_challenge:
            save_fields.extend(["_pending_auth_code", "_challenge_state"])
        job.save(update_fields=save_fields)
    except TradingAccountSyncJob.DoesNotExist:
        return
    except Exception as exc:
        logger.exception("Trading account synchronization job %s failed", job_id)
        try:
            job = TradingAccountSyncJob.objects.get(pk=job_id)
            job.status = TradingAccountSyncJob.Status.FAILED
            job.progress_message = "La synchronisation a échoué."
            # str(exc) can be empty (e.g. some network errors); never leave
            # the UI without an explanation.
            job.error_message = str(exc).strip() or (
                f"Erreur inattendue pendant la synchronisation "
                f"({type(exc).__name__})."
            )
            job.finished_at = timezone.now()
            job.save(update_fields=[
                "status", "progress_message", "error_message", "finished_at", "updated_at",
            ])
        except TradingAccountSyncJob.DoesNotExist:
            pass
    finally:
        close_old_connections()
