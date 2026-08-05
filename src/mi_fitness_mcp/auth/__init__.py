"""Authentication helpers for Mi Fitness cloud API."""

import json
import logging
import re
from contextlib import suppress
from dataclasses import asdict, dataclass

import keyring
from keyring.errors import PasswordDeleteError

logger = logging.getLogger(__name__)


SERVICE_NAME = "mi-fitness-mcp"
ACCOUNT_NAME = "mi_fitness_auth"
LEGACY_USER_ACCOUNT = f"{ACCOUNT_NAME}_user_id"
LEGACY_TOKEN_ACCOUNT = f"{ACCOUNT_NAME}_pass_token"


@dataclass(frozen=True)
class MiFitnessCredentials:
    user_id: str
    pass_token: str
    version: int = 1


class CredentialStore:
    def save(self, credentials: MiFitnessCredentials) -> None:
        keyring.set_password(SERVICE_NAME, ACCOUNT_NAME, json.dumps(asdict(credentials)))

    def load(self) -> MiFitnessCredentials | None:
        raw = keyring.get_password(SERVICE_NAME, ACCOUNT_NAME)
        if raw:
            try:
                payload = json.loads(raw)
                if payload.get("version") != 1:
                    raise ValueError("unsupported credential version")
                return MiFitnessCredentials(
                    user_id=str(payload["user_id"]),
                    pass_token=str(payload["pass_token"]),
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                logger.error("Stored Mi Fitness credentials are invalid")
                return None
        user_id = keyring.get_password(SERVICE_NAME, LEGACY_USER_ACCOUNT)
        pass_token = keyring.get_password(SERVICE_NAME, LEGACY_TOKEN_ACCOUNT)
        if not user_id or not pass_token:
            return None
        credentials = MiFitnessCredentials(user_id=user_id, pass_token=pass_token)
        self.save(credentials)
        self._delete_account(LEGACY_USER_ACCOUNT)
        self._delete_account(LEGACY_TOKEN_ACCOUNT)
        return credentials

    def delete(self) -> None:
        self._delete_account(ACCOUNT_NAME)
        self._delete_account(LEGACY_USER_ACCOUNT)
        self._delete_account(LEGACY_TOKEN_ACCOUNT)

    def _delete_account(self, account: str) -> None:
        with suppress(PasswordDeleteError):
            keyring.delete_password(SERVICE_NAME, account)


credential_store = CredentialStore()


def mask_account_id(account_id: str | None, visible_suffix: int = 4) -> str | None:
    """Mask an account identifier while retaining a short suffix for recognition."""
    if not account_id:
        return None
    if len(account_id) <= visible_suffix:
        return "*" * len(account_id)
    return f"{'*' * (len(account_id) - visible_suffix)}{account_id[-visible_suffix:]}"


def sanitize_diagnostic(
    message: object,
    *,
    user_id: str | None = None,
    pass_token: str | None = None,
) -> str:
    """Remove credential values and cookie-style fields from diagnostic text."""
    sanitized = str(message)
    if pass_token:
        sanitized = sanitized.replace(pass_token, "[REDACTED]")
    if user_id:
        sanitized = sanitized.replace(user_id, mask_account_id(user_id) or "[REDACTED]")
    sanitized = re.sub(
        r"(?i)(passToken|pass_token|token)(\s*[=:]\s*)[^;\s,]+",
        r"\1\2[REDACTED]",
        sanitized,
    )
    if not user_id:
        sanitized = re.sub(
            r"(?i)(userId|user_id)(\s*[=:]\s*)[^;\s,]+",
            r"\1\2[REDACTED]",
            sanitized,
        )
    return sanitized


def save_mi_fitness_token(user_id: str, pass_token: str) -> None:
    try:
        credential_store.save(MiFitnessCredentials(user_id=user_id, pass_token=pass_token))
    except Exception:
        logger.exception("Failed to save Mi Fitness credentials")
        raise


def load_mi_fitness_token() -> tuple[str | None, str | None]:
    try:
        credentials = credential_store.load()
        if credentials:
            return credentials.user_id, credentials.pass_token
        return None, None
    except Exception:
        logger.exception("Failed to load Mi Fitness credentials")
        return None, None


def delete_mi_fitness_token() -> None:
    try:
        credential_store.delete()
    except Exception:
        logger.exception("Failed to delete Mi Fitness credentials")
