"""Local login credentials for unattended sign-in (ID number + phone or email).

Credentials are read ONLY from the local machine: environment variables or a gitignored
JSON file. They are never passed through the model, never returned by any tool, and
never written to logs or screenshots metadata. Only masked forms are ever surfaced.

Sources (first match wins per field):
  1. Environment: SHIKUM_ID_NUMBER, SHIKUM_LOGIN_PHONE, SHIKUM_LOGIN_EMAIL, SHIKUM_LOGIN_METHOD
  2. JSON file at SHIKUM_CREDENTIALS_FILE (default: ./.shikum_credentials.json):
     {"id_number": "...", "phone": "...", "email": "...", "method": "phone" | "email"}
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path


class CredentialsError(ValueError):
    """Raised when locally configured credentials are present but invalid."""


def is_valid_israeli_id(id_number: str) -> bool:
    """Validate an Israeli ID number (תעודת זהות) using the official check-digit algorithm."""
    digits = re.sub(r"\D", "", id_number or "")
    if not digits or len(digits) > 9:
        return False
    digits = digits.zfill(9)
    total = 0
    for i, ch in enumerate(digits):
        n = int(ch) * (1 if i % 2 == 0 else 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    return f"***-***-{digits[-4:]}" if len(digits) >= 4 else "***"


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


@dataclass(frozen=True)
class LoginCredentials:
    id_number: str
    method: str  # "phone" or "email"
    contact: str

    def __repr__(self) -> str:  # never leak values through repr/logging
        return f"LoginCredentials(method={self.method!r}, contact={self.masked_contact!r})"

    __str__ = __repr__

    @property
    def masked_contact(self) -> str:
        return _mask_phone(self.contact) if self.method == "phone" else _mask_email(self.contact)


def _credentials_file() -> Path:
    custom = os.environ.get("SHIKUM_CREDENTIALS_FILE", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (Path.cwd() / ".shikum_credentials.json").resolve()


def load_login_credentials() -> LoginCredentials | None:
    """Return locally configured credentials, or None if none are configured.

    Raises CredentialsError if credentials are configured but incomplete or invalid.
    """
    file_data: dict[str, str] = {}
    path = _credentials_file()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CredentialsError(f"Cannot read credentials file {path}: {exc}") from exc
        if isinstance(raw, dict):
            file_data = {str(k): str(v) for k, v in raw.items() if v is not None}

    def pick(env_key: str, file_key: str) -> str:
        return (os.environ.get(env_key, "").strip() or file_data.get(file_key, "").strip())

    id_number = re.sub(r"\D", "", pick("SHIKUM_ID_NUMBER", "id_number"))
    phone = pick("SHIKUM_LOGIN_PHONE", "phone")
    email = pick("SHIKUM_LOGIN_EMAIL", "email")
    method = pick("SHIKUM_LOGIN_METHOD", "method").lower()

    if not (id_number or phone or email):
        return None
    if not id_number:
        raise CredentialsError("SHIKUM_ID_NUMBER / id_number is missing.")
    if not is_valid_israeli_id(id_number):
        raise CredentialsError("The configured ID number fails the Israeli check-digit validation.")

    if method not in {"", "phone", "email"}:
        raise CredentialsError("SHIKUM_LOGIN_METHOD must be 'phone' or 'email'.")
    if not method:
        method = "phone" if phone else "email"

    contact = phone if method == "phone" else email
    if not contact:
        raise CredentialsError(f"Login method is '{method}' but no {method} is configured.")
    if method == "email" and "@" not in contact:
        raise CredentialsError("The configured email address is invalid.")
    if method == "phone":
        contact = re.sub(r"[^\d+]", "", contact)
        if len(re.sub(r"\D", "", contact)) < 9:
            raise CredentialsError("The configured phone number is invalid.")

    return LoginCredentials(id_number=id_number.zfill(9), method=method, contact=contact)
