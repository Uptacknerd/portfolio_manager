"""Encryption utilities for sensitive broker credentials.

Uses Fernet symmetric encryption (AES-128-CBC + HMAC-SHA256) to encrypt
broker passwords and session tokens before storing them in the database.

The encryption key comes from the master key managed by
:mod:`trading_accounts.key_manager`: the ``BROKER_ENCRYPTION_KEY`` env var if
set, otherwise the per-user key file created on first launch. Legacy
PBKDF2 derivations from Django's ``SECRET_KEY`` are kept only to decrypt data
encrypted by older versions (see the ``reencrypt_secrets`` management command).
"""

from __future__ import annotations

import base64
from typing import Final

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from django.conf import settings

from .key_manager import get_master_fernet_key


# Salt for key derivation - change this if you need to re-encrypt all data
_KEY_SALT: Final[bytes] = b"portfolio_manager_broker_encryption_v1_"

# Historical development SECRET_KEY, kept only to decrypt records encrypted
# before the master key file was introduced.
_LEGACY_DEV_SECRET_KEY: Final[str] = (
    "django-insecure-your-secret-key-change-in-production"
)


def _derive_fernet_key(secret: str, salt: bytes) -> Fernet:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100_000,
    )
    return Fernet(base64.urlsafe_b64encode(kdf.derive(secret.encode())))


def _get_fernet() -> Fernet:
    """Build a Fernet instance from the active master key.

    Uses BROKER_ENCRYPTION_KEY env var if set, otherwise the key file created
    on first launch (see :mod:`trading_accounts.key_manager`).
    """
    return Fernet(get_master_fernet_key())


def _legacy_ferrets() -> list[Fernet]:
    """Return candidate legacy keys for decrypting pre-master-key records.

    Tries, in order: the current SECRET_KEY (deployments that still use a
    static SECRET_KEY), then the historical development SECRET_KEY (records
    encrypted before the key file existed).
    """
    candidates = [settings.SECRET_KEY]
    if settings.SECRET_KEY != _LEGACY_DEV_SECRET_KEY:
        candidates.append(_LEGACY_DEV_SECRET_KEY)
    return [_derive_fernet_key(secret, _KEY_SALT) for secret in candidates]


def encrypt_value(plaintext: str) -> str:
    """Encrypt a string value.

    Args:
        plaintext: The string to encrypt.

    Returns:
        Base64-encoded encrypted string (safe for DB storage).

    Raises:
        ValueError: If plaintext is empty.
    """
    if not plaintext:
        raise ValueError("Cannot encrypt empty string")
    f = _get_fernet()
    return f.encrypt(plaintext.encode()).decode()


def decrypt_value(ciphertext: str) -> str:
    """Decrypt a previously encrypted string.

    Args:
        ciphertext: The base64-encoded encrypted string.

    Returns:
        The decrypted plaintext string.

    Raises:
        InvalidToken: If the ciphertext is invalid or key mismatch.
        ValueError: If ciphertext is empty.
    """
    if not ciphertext:
        raise ValueError("Cannot decrypt empty string")
    f = _get_fernet()
    try:
        return f.decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        # Allow decryption of ciphertext produced before the master key was
        # introduced (SECRET_KEY-derived). Run `manage.py reencrypt_secrets`
        # to migrate existing records to the active key.
        for legacy in _legacy_ferrets():
            try:
                return legacy.decrypt(ciphertext.encode()).decode()
            except InvalidToken:
                continue
        raise


def is_encrypted(value: str) -> bool:
    """Check if a value appears to be Fernet-encrypted.

    Useful for migration scenarios where some values may be plaintext.
    """
    if not value:
        return False
    try:
        # Fernet tokens start with a version byte (0x80) and are base64-encoded
        decoded = base64.urlsafe_b64decode(value.encode())
        return len(decoded) > 0 and decoded[0] == 0x80
    except Exception:
        return False


# --- OS keyring envelope encryption -------------------------------------
#
# Anything deposited in the OS keyring is Fernet-encrypted with the master
# key before being stored, so a raw keyring dump (or another application
# reading the same keyring) only ever sees ciphertext.


def encrypt_for_keyring(plaintext: str) -> str:
    """Encrypt a value before depositing it in the OS keyring."""
    if not plaintext:
        raise ValueError("Cannot encrypt empty string")
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_from_keyring(stored: str) -> str:
    """Decrypt a value read from the OS keyring.

    Accepts both envelope-encrypted values and legacy plaintext entries so
    existing keyring data keeps working until it is rewritten.
    """
    if not stored:
        raise ValueError("Cannot decrypt empty string")
    if not is_encrypted(stored):
        # Legacy plaintext entry written before envelope encryption.
        return stored
    return _get_fernet().decrypt(stored.encode()).decode()
