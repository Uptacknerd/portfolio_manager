"""Master key management for the portfolio manager.

On first launch the application generates a strong random key (32 bytes) and
stores it in a dedicated key file outside the repository, with restrictive
permissions (0600 on POSIX). This key is the root of trust for:

* Fernet encryption of broker credentials and session tokens stored in the
  database (see :mod:`trading_accounts.encryption`);
* Fernet envelope encryption of everything deposited in the OS keyring, so a
  raw keyring dump is useless without the key file;
* Django's ``SECRET_KEY`` (cookie signing, CSRF tokens, password reset
  tokens), derived from the same key file via PBKDF2.

Resolution order for the encryption key:

1. ``BROKER_ENCRYPTION_KEY`` environment variable (base64, 32 bytes) — for
   managed deployments that inject the key through a secret manager.
2. The key file (created on first launch if absent).

The key file location can be overridden with ``PORTFOLIO_KEY_FILE``.
"""

from __future__ import annotations

import base64
import os
import secrets
import stat
import sys
from pathlib import Path
from typing import Final

# Salt for deriving Django's SECRET_KEY from the master key. Distinct from the
# broker-encryption salt so the two derived keys never collide.
SECRET_KEY_SALT: Final[bytes] = b"portfolio_manager_django_secret_key_v1_"

_KEY_FILE_ENV_VAR: Final[str] = "PORTFOLIO_KEY_FILE"
_KEY_FILE_NAME: Final[str] = "secret.key"
_APP_DIR_NAME: Final[str] = "portfolio-manager"


class KeyFileError(ValueError):
    """Raised when the master key cannot be created, read, or is invalid.

    Subclasses ``ValueError`` so existing callers that guard decryption and
    re-encryption loops with ``except ValueError`` keep working.
    """


def get_key_file_path() -> Path:
    """Return the path of the master key file.

    Resolution order: ``PORTFOLIO_KEY_FILE`` env var, then the per-user data
    directory (``~/.local/share/portfolio-manager`` on Linux, ``%APPDATA%``
    on Windows, ``~/Library/Application Support`` on macOS).
    """
    override = os.environ.get(_KEY_FILE_ENV_VAR)
    if override:
        return Path(override).expanduser()
    return default_key_file_path()


def default_key_file_path() -> Path:
    """Return the default per-user key file path for the current OS."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(
            os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")
        )
    return base / _APP_DIR_NAME / _KEY_FILE_NAME


def _restrict_permissions(path: Path) -> None:
    """Make the key file readable only by its owner (POSIX)."""
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)  # 0600
    except OSError:
        # Windows does not support POSIX permission bits; ACLs inherited from
        # the user profile apply instead.
        pass


def _restrict_directory(path: Path) -> None:
    """Make the key directory accessible only by its owner (POSIX).

    Best effort: a pre-existing shared directory may refuse the chmod, in
    which case we only warn (the key file itself is still 0600).
    """
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)  # 0700
    except OSError:
        import logging

        logging.getLogger(__name__).warning(
            "Could not restrict permissions on key directory %s", path
        )


def load_or_create_key_file() -> bytes:
    """Load the master key, creating the key file on first launch.

    Returns:
        The 32 raw key bytes.

    Raises:
        KeyFileError: If the key file exists but cannot be read or is invalid.
    """
    path = get_key_file_path()
    if path.exists():
        try:
            content = path.read_text(encoding="ascii").strip()
        except OSError as exc:
            raise KeyFileError(
                f"Cannot read the encryption key file {path}: {exc}"
            ) from exc
        try:
            key = base64.urlsafe_b64decode(content.encode())
        except Exception as exc:  # noqa: BLE001 - any decode failure is invalid
            raise KeyFileError(
                f"Invalid content in the encryption key file {path}"
            ) from exc
        if len(key) != 32:
            raise KeyFileError(
                f"The encryption key file {path} must contain a base64-encoded "
                "32-byte key"
            )
        return key

    # First launch: generate a strong random key and persist it.
    key = secrets.token_bytes(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _restrict_directory(path.parent)
        # Create with restrictive permissions from the start to avoid a window
        # where the file is world-readable.
        fd = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            stat.S_IRUSR | stat.S_IWUSR,
        )
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(base64.urlsafe_b64encode(key).decode())
        _restrict_permissions(path)
    except FileExistsError:
        # Another process won the race; load what it created.
        return load_or_create_key_file()
    except OSError as exc:
        raise KeyFileError(
            f"Cannot create the encryption key file {path}: {exc}"
        ) from exc
    return key


def get_master_key() -> bytes:
    """Return the active 32-byte master key.

    Resolution order: ``BROKER_ENCRYPTION_KEY`` env var, then the key file.
    """
    env_key = os.environ.get("BROKER_ENCRYPTION_KEY")
    if env_key:
        try:
            key = base64.urlsafe_b64decode(env_key.encode())
        except Exception as exc:  # noqa: BLE001 - any decode failure is invalid
            raise KeyFileError(
                "BROKER_ENCRYPTION_KEY must be a valid base64-encoded string"
            ) from exc
        if len(key) != 32:
            raise KeyFileError(
                "BROKER_ENCRYPTION_KEY must be 32 bytes (base64-encoded)"
            )
        return key
    return load_or_create_key_file()


def get_master_fernet_key() -> bytes:
    """Return the master key as a base64-encoded Fernet key."""
    return base64.urlsafe_b64encode(get_master_key())


def get_django_secret_key() -> str:
    """Derive Django's SECRET_KEY from the master key.

    ``DJANGO_SECRET_KEY`` env var takes precedence for deployments that want
    an independent signing key. Otherwise a PBKDF2-derived key is used so the
    raw master key is never exposed to Django internals.
    """
    env_key = os.environ.get("DJANGO_SECRET_KEY")
    if env_key:
        return env_key

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=SECRET_KEY_SALT,
        iterations=100_000,
    )
    derived = kdf.derive(get_master_key())
    return base64.urlsafe_b64encode(derived).decode()