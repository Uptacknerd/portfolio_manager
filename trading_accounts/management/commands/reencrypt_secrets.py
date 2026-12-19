"""Re-encrypt database secrets with the active master key.

Use this after introducing the master key file (or after rotating
BROKER_ENCRYPTION_KEY) so existing records encrypted with an older key are
rewrapped with the current one. Values that cannot be decrypted with any
known key are reported and left untouched.
"""

from __future__ import annotations

from cryptography.fernet import InvalidToken
from django.core.management.base import BaseCommand

from trading_accounts.encryption import decrypt_value, encrypt_value, is_encrypted
from trading_accounts.models import TradingAccount, TradingAccountSyncJob

FIELDS = ("_broker_username", "_broker_password", "_session_token")


class Command(BaseCommand):
    help = (
        "Re-encrypt broker credentials and session tokens with the active "
        "master key (BROKER_ENCRYPTION_KEY env var or key file)."
    )

    def handle(self, *args, **options):
        reencrypted = 0
        skipped = 0
        failed = 0

        for account in TradingAccount.objects.all():
            updates = {}
            for field in FIELDS:
                value = getattr(account, field)
                if not value:
                    continue
                if not is_encrypted(value):
                    # Legacy plaintext: wrap it with the active key.
                    updates[field] = encrypt_value(value)
                    continue
                try:
                    plaintext = decrypt_value(value)
                except (InvalidToken, ValueError):
                    self.stderr.write(
                        self.style.WARNING(
                            f"Account {account.pk}: {field} cannot be "
                            "decrypted with any known key; left untouched."
                        )
                    )
                    failed += 1
                    continue
                updates[field] = encrypt_value(plaintext)
            if updates:
                TradingAccount.objects.filter(pk=account.pk).update(**updates)
                reencrypted += 1

        for job in TradingAccountSyncJob.objects.exclude(_challenge_state=""):
            value = job._challenge_state
            try:
                plaintext = (
                    decrypt_value(value)
                    if is_encrypted(value)
                    else value
                )
            except (InvalidToken, ValueError):
                self.stderr.write(
                    self.style.WARNING(
                        f"Sync job {job.pk}: challenge_state cannot be "
                        "decrypted with any known key; left untouched."
                    )
                )
                failed += 1
                continue
            TradingAccountSyncJob.objects.filter(pk=job.pk).update(
                _challenge_state=encrypt_value(plaintext)
            )
            reencrypted += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {reencrypted} record(s) re-encrypted, "
                f"{skipped} skipped, {failed} field(s) failed."
            )
        )