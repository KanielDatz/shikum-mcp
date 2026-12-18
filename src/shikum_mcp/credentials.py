"""Local login credentials for unattended sign-in (ID number + phone or email).

Credentials are read ONLY from the local machine: environment variables or a gitignored
JSON file. They are never passed through the model, never returned by any tool, and
never written to logs or screenshots metadata. Only masked forms are ever surfaced.

Sources (first match wins per field):
  1. Environment: SHIKUM_ID_NUMBER, SHIKUM_LOGIN_PHONE, SHIKUM_LOGIN_EMAIL, SHIKUM_LOGIN_METHOD
  2. OS keyring (service "shikum-mcp"), when the optional `keyring` package is installed
  3. JSON file at SHIKUM_CREDENTIALS_FILE (default: ~/.config/shikum-mcp/credentials.json, or
     ./.shikum_credentials.json if that legacy file exists). Must be mode 0600 or it is refused:
     {"id_number": "...", "phone": "...", "email": "...", "method": "phone" | "email"}

`shikum-mcp init` writes them; no MCP tool can.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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
    from shikum_mcp.settings import credentials_path

    return credentials_path()


def check_private_file(path: Path) -> None:
    """Refuse a credentials file that other users can read or that someone else owns."""
    if os.name == "nt":
        return
    import stat as _stat

    st = path.stat()
    if st.st_uid != os.getuid():
        raise CredentialsError(f"{path} is owned by another user; refusing to use it.")
    if _stat.S_IMODE(st.st_mode) & 0o077:
        raise CredentialsError(
            f"{path} can be read by other users (mode {oct(_stat.S_IMODE(st.st_mode))}). "
            f"Run: chmod 600 {path}   (or re-run shikum-mcp init)"
        )


KEYRING_SERVICE = "shikum-mcp"
_KEYRING_FIELDS = ("id_number", "phone", "email", "method")


def _keyring() -> Any:
    try:
        import keyring  # optional
        from keyring.backends import fail

        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:
        return None


def keyring_available() -> bool:
    return _keyring() is not None


def _keyring_data() -> dict[str, str]:
    kr = _keyring()
    if kr is None:
        return {}
    out: dict[str, str] = {}
    for key in _KEYRING_FIELDS:
        try:
            value = kr.get_password(KEYRING_SERVICE, key)
        except Exception:
            value = None
        if value:
            out[key] = value
    return out


def save_login_credentials(id_number: str, method: str, contact: str, store: str) -> str:
    """Validate and store credentials. Returns where they went ("keyring" or the file path).

    For store="env" nothing is written: the caller prints the variables to set.
    """
    digits = re.sub(r"\D", "", id_number or "")
    if not is_valid_israeli_id(digits):
        raise CredentialsError("The ID number fails the Israeli check-digit validation.")
    if method not in {"phone", "email"}:
        raise CredentialsError("method must be 'phone' or 'email'.")
    if method == "email" and "@" not in contact:
        raise CredentialsError("The email address is invalid.")
    if method == "phone" and len(re.sub(r"\D", "", contact)) < 9:
        raise CredentialsError("The phone number is invalid.")
    record = {"id_number": digits.zfill(9), "method": method, "phone": "", "email": ""}
    record[method] = contact.strip()
    if store == "env":
        return "env"
    if store == "keyring":
        kr = _keyring()
        if kr is None:
            raise CredentialsError("No OS keyring is available here; choose 'file' or 'env'.")
        for key, value in record.items():
            if value:
                kr.set_password(KEYRING_SERVICE, key, value)
            else:
                try:
                    kr.delete_password(KEYRING_SERVICE, key)
                except Exception:
                    pass
        return "keyring"
    from shikum_mcp.settings import write_private

    path = _credentials_file()
    write_private(path, json.dumps({k: v for k, v in record.items() if v}, ensure_ascii=False, indent=2))
    return str(path)


def credentials_status() -> dict[str, Any]:
    """Safe summary for tools and doctor: never the ID number, contact masked."""
    try:
        creds = load_login_credentials()
    except CredentialsError as exc:
        return {"configured": False, "valid": False, "error": str(exc)}
    if creds is None:
        return {"configured": False, "valid": False}
    return {"configured": True, "valid": True, "method": creds.method, "sent_to": creds.masked_contact}


def load_login_credentials() -> LoginCredentials | None:
    """Return locally configured credentials, or None if none are configured.

    Raises CredentialsError if credentials are configured but incomplete or invalid.
    """
    file_data: dict[str, str] = {}
    keyring_data = _keyring_data()
    path = _credentials_file()
    if path.exists():
        check_private_file(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CredentialsError(f"Cannot read credentials file {path}: {exc}") from exc
        if isinstance(raw, dict):
            file_data = {str(k): str(v) for k, v in raw.items() if v is not None}

    def pick(env_key: str, file_key: str) -> str:
        return (
            os.environ.get(env_key, "").strip()
            or keyring_data.get(file_key, "").strip()
            or file_data.get(file_key, "").strip()
        )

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
