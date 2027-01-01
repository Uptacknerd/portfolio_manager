"""Encryption utilities for sensitive broker credentials.

Uses Fernet symmetric encryption (AES-128-CBC + HMAC-SHA256) to encrypt
broker passwords and session tokens before storing them in the database.

The encryption key comes from the master key managed by
:mod:`trading_accounts.key_manager`: the ``BROKER_ENCRYPTION_KEY`` env var if
set, otherwise the per-user key file created on first launch. Only the active
master key can decrypt stored values; if the key is lost or rotated, run
``manage.py reencrypt_secrets`` after restoring access to the key material.
"""

from __future__ import annotations

import base64
import binascii

from cryptography.fernet import Fernet, InvalidToken

from .key_manager import get_master_fernet_key


def _get_fernet() -> Fernet:
    """Build a Fernet instance from the active master key.

    Uses BROKER_ENCRYPTION_KEY env var if set, otherwise the key file created
    on first launch (see :mod:`trading_accounts.key_manager`).
    """
    return Fernet(get_master_fernet_key())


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
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise InvalidToken(
            "Value was not encrypted with the active master key. If the key "
            "file or BROKER_ENCRYPTION_KEY changed, restore the original key "
            "material or re-encrypt the data."
        ) from exc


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
    except (binascii.Error, ValueError):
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
