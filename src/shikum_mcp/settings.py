"""User settings for shikum-mcp: one local config file, safest defaults, private file modes.

Precedence per setting: environment variable > config file > default.

Config file: SHIKUM_CONFIG_FILE, else ~/.config/shikum-mcp/config.json (mode 0600).
Written by `shikum-mcp init` (a person at a terminal) or, for settings that only make things
safer, by the `configure_shikum` MCP tool.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

OTP_MODES = ("manual", "agent_email")
SEND_POLICIES = ("drafts_only", "confirm_each", "auto")
CREDENTIAL_STORES = ("keyring", "env", "file")
SCREENSHOT_SCOPES = ("form", "full")

# Ranked from safest to least safe: an agent may move a setting toward the safe end only.
_SEND_POLICY_RANK = {p: i for i, p in enumerate(SEND_POLICIES)}
_OTP_MODE_RANK = {m: i for i, m in enumerate(OTP_MODES)}

# Portal login code e-mail (as seen on 2026-12-19)
OTP_EMAIL_SENDER = "shemesh_preprod@mod.gov.il"
OTP_EMAIL_SUBJECT_PREFIX = "אגף שיקום - קוד אימות לצורך התחברות לאזור האישי"
OTP_VALID_SECONDS = 300
AGENT_EMAIL_MAX_CODE_REQUESTS = 2
AGENT_EMAIL_WINDOW_SECONDS = 600

# What the portal accepts for upload; parse_receipt also reads plain-text receipts.
UPLOAD_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".doc", ".docx")
PARSE_EXTENSIONS = UPLOAD_EXTENSIONS + (".txt", ".md")
ATTACHMENT_EXTENSIONS = PARSE_EXTENSIONS
MANUAL_MAX_CODE_REQUESTS = 3


@dataclass
class Settings:
    otp_mode: str = "manual"
    send_policy: str = "drafts_only"
    credential_store: str = "keyring"
    attachment_dir: str = "~/ShikumInbox"
    max_file_mb: float = 10.0
    screenshot_retention_hours: float = 24.0
    redact_screenshots: bool = True
    screenshot_scope: str = "form"
    history_retention_days: int = 365
    chromium_path: str = ""
    headless: bool = False
    proxy: str = ""
    no_sandbox: bool = False
    ignore_https_errors: bool = False
    notify_draft_screenshot: bool = True
    notify_request_number: bool = True
    sources: dict[str, str] = field(default_factory=dict)

    def attachment_root(self) -> Path:
        return Path(self.attachment_dir).expanduser().resolve()

    def public_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if d.get("proxy"):
            d["proxy"] = _mask_proxy(d["proxy"])
        return d


# Environment variable for each setting
ENV_KEYS: dict[str, str] = {
    "otp_mode": "SHIKUM_OTP_MODE",
    "send_policy": "SHIKUM_SEND_POLICY",
    "credential_store": "SHIKUM_CREDENTIAL_STORE",
    "attachment_dir": "SHIKUM_ATTACHMENT_DIR",
    "max_file_mb": "SHIKUM_MAX_FILE_MB",
    "screenshot_retention_hours": "SHIKUM_SCREENSHOT_RETENTION_HOURS",
    "redact_screenshots": "SHIKUM_REDACT_SCREENSHOTS",
    "screenshot_scope": "SHIKUM_SCREENSHOT_SCOPE",
    "history_retention_days": "SHIKUM_HISTORY_RETENTION_DAYS",
    "chromium_path": "SHIKUM_CHROMIUM_PATH",
    "headless": "SHIKUM_HEADLESS",
    "proxy": "SHIKUM_PROXY",
    "no_sandbox": "SHIKUM_NO_SANDBOX",
    "ignore_https_errors": "SHIKUM_IGNORE_HTTPS_ERRORS",
}


def _mask_proxy(proxy: str) -> str:
    from urllib.parse import urlparse

    try:
        p = urlparse(proxy if "://" in proxy else f"http://{proxy}")
        host = p.hostname or ""
        return f"{p.scheme}://{'***@' if p.username else ''}{host}{':' + str(p.port) if p.port else ''}"
    except Exception:
        return "***"


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "").strip() or str(Path.home() / ".config")
    return Path(base).expanduser().resolve() / "shikum-mcp"


def data_dir() -> Path:
    custom = os.environ.get("SHIKUM_DATA_DIR", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    base = os.environ.get("XDG_DATA_HOME", "").strip() or str(Path.home() / ".local" / "share")
    return Path(base).expanduser().resolve() / "shikum-mcp"


def _pick(env_key: str, legacy_name: str, default: Path) -> Path:
    """env var > an existing legacy path in the working directory > the per-user default."""
    custom = os.environ.get(env_key, "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    legacy = (Path.cwd() / legacy_name).resolve()
    if legacy.exists():
        return legacy
    return default


def credentials_path() -> Path:
    return _pick("SHIKUM_CREDENTIALS_FILE", ".shikum_credentials.json", config_dir() / "credentials.json")


def profile_dir() -> Path:
    return _pick("SHIKUM_BROWSER_PROFILE", ".browser_profile", data_dir() / "browser_profile")


def screenshot_dir() -> Path:
    return _pick("SHIKUM_SCREENSHOT_DIR", ".draft_screenshots", data_dir() / "screenshots")


def state_dir() -> Path:
    return _pick("SHIKUM_STATE_DIR", ".shikum_state", data_dir() / "state")


def protected_paths() -> list[Path]:
    """Never readable or uploadable as attachments, even inside the attachment folder."""
    return [config_path().parent, config_dir(), credentials_path(), profile_dir(), screenshot_dir(), state_dir()]


def risky_switches(s: "Settings | None" = None) -> list[str]:
    s = s or load_settings()
    out = []
    if s.ignore_https_errors:
        out.append("ignore_https_errors is on: TLS certificate errors are ignored (only for a proxy that re-signs TLS)")
    if s.no_sandbox:
        out.append("no_sandbox is on: Chromium runs without its sandbox (only for locked-down containers)")
    return out


def config_path() -> Path:
    custom = os.environ.get("SHIKUM_CONFIG_FILE", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return config_dir() / "config.json"


def config_file_warning() -> str | None:
    """A visible warning when no config file is found, instead of silently using the defaults.

    In a container with an ephemeral HOME, ~/.config disappears on restart and every setting
    (send_policy, otp_mode, ...) quietly falls back to its safe default. Say so.
    """
    path = config_path()
    if path.exists():
        return None
    from_env = sorted(k for k in ENV_KEYS.values() if os.environ.get(k, "").strip())
    env_note = f" Settings from environment variables still apply: {', '.join(from_env)}." if from_env else ""
    if os.environ.get("SHIKUM_CONFIG_FILE", "").strip():
        return (
            f"SHIKUM_CONFIG_FILE points to {path}, which does not exist. The safe defaults are in use "
            "(send_policy=drafts_only, otp_mode=manual). Check the path or the volume it is on, or run "
            f"`shikum-mcp init` to create it.{env_note}"
        )
    return (
        f"No config file at {path}: the safe defaults are in use (send_policy=drafts_only, "
        "otp_mode=manual). Run `shikum-mcp init`. In a container whose HOME is not kept between "
        "restarts, put the config on a persistent path and set SHIKUM_CONFIG_FILE (and "
        f"SHIKUM_CREDENTIALS_FILE / SHIKUM_DATA_DIR for the login details and state).{env_note}"
    )


# ---------------- private files ----------------


def ensure_private_dir(path: Path) -> Path:
    """Create (or tighten) a directory to mode 0700."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        if stat.S_IMODE(path.stat().st_mode) != 0o700:
            path.chmod(0o700)
    except OSError:
        pass
    return path


def tighten_file(path: Path) -> None:
    """Make an existing file 0600 (like ssh, but fixing instead of refusing)."""
    try:
        if path.exists() and stat.S_IMODE(path.stat().st_mode) & 0o077:
            path.chmod(0o600)
    except OSError:
        pass


def write_private(path: Path, text: str) -> None:
    """Atomically write a 0600 file inside a 0700 directory."""
    ensure_private_dir(path.parent)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def file_mode(path: Path) -> str | None:
    try:
        return oct(stat.S_IMODE(path.stat().st_mode))
    except OSError:
        return None


# ---------------- load / save ----------------


def _coerce(name: str, value: Any) -> Any:
    kind = {f.name: f.type for f in fields(Settings)}[name]
    if kind in ("bool", bool):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}
    if kind in ("float", float):
        return float(value)
    if kind in ("int", int):
        return int(float(value))
    return str(value).strip()


def _validate(s: Settings) -> None:
    if s.otp_mode not in OTP_MODES:
        raise ValueError(f"otp_mode must be one of {OTP_MODES}")
    if s.send_policy not in SEND_POLICIES:
        raise ValueError(f"send_policy must be one of {SEND_POLICIES}")
    if s.credential_store not in CREDENTIAL_STORES:
        raise ValueError(f"credential_store must be one of {CREDENTIAL_STORES}")
    if s.screenshot_scope not in SCREENSHOT_SCOPES:
        raise ValueError(f"screenshot_scope must be one of {SCREENSHOT_SCOPES}")
    if not (0 < s.max_file_mb <= 50):
        raise ValueError("max_file_mb must be between 0 and 50")
    if s.screenshot_retention_hours < 0 or s.history_retention_days < 0:
        raise ValueError("retention values cannot be negative")


def read_config_file() -> dict[str, Any]:
    path = config_path()
    if not path.exists():
        return {}
    tighten_file(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_settings() -> Settings:
    s = Settings()
    sources = {f.name: "default" for f in fields(Settings) if f.name != "sources"}
    file_data = read_config_file()
    for name in list(sources):
        if name in file_data and file_data[name] is not None:
            try:
                setattr(s, name, _coerce(name, file_data[name]))
                sources[name] = "config"
            except (TypeError, ValueError):
                pass
        env_key = ENV_KEYS.get(name)
        if env_key and os.environ.get(env_key, "").strip():
            try:
                setattr(s, name, _coerce(name, os.environ[env_key]))
                sources[name] = f"env:{env_key}"
            except (TypeError, ValueError):
                pass
    # Legacy kill switch: SHIKUM_AUTO_SUBMIT=0 always means drafts only.
    if os.environ.get("SHIKUM_AUTO_SUBMIT", "").strip().lower() in {"0", "false", "no", "off"}:
        s.send_policy = "drafts_only"
        sources["send_policy"] = "env:SHIKUM_AUTO_SUBMIT=0"
    try:
        _validate(s)
    except ValueError:
        # A broken value never loosens anything: fall back to the safe defaults for policy keys
        safe = Settings()
        if s.screenshot_scope not in SCREENSHOT_SCOPES:
            s.screenshot_scope = safe.screenshot_scope
            sources["screenshot_scope"] = "default (invalid value ignored)"
        for key in ("otp_mode", "send_policy"):
            if getattr(s, key) not in (OTP_MODES if key == "otp_mode" else SEND_POLICIES):
                setattr(s, key, getattr(safe, key))
                sources[key] = "default (invalid value ignored)"
    s.sources = sources
    return s


def save_settings(changes: dict[str, Any]) -> Settings:
    """Merge `changes` into the config file (0600) and return the new effective settings."""
    known = {f.name for f in fields(Settings)} - {"sources"}
    data = read_config_file()
    for key, value in changes.items():
        if key not in known:
            raise ValueError(f"Unknown setting: {key}")
        data[key] = _coerce(key, value)
    probe = Settings(**{k: v for k, v in data.items() if k in known})
    _validate(probe)
    write_private(config_path(), json.dumps(data, ensure_ascii=False, indent=2))
    return load_settings()


def is_safer_or_equal(key: str, current: Any, new: Any) -> bool:
    """True when an agent (not a person at a terminal) may make this change."""
    if key == "send_policy":
        return _SEND_POLICY_RANK.get(new, 99) <= _SEND_POLICY_RANK.get(current, 99)
    if key == "otp_mode":
        return _OTP_MODE_RANK.get(new, 99) <= _OTP_MODE_RANK.get(current, 99)
    if key == "max_file_mb":
        return float(new) <= float(current)
    if key == "redact_screenshots":
        return bool(new) or not bool(current)
    if key == "screenshot_retention_hours":
        return float(new) <= float(current) or float(current) == 0
    if key == "history_retention_days":
        return True  # duplicate protection uses it; any value is a user preference
    if key in ("headless", "notify_draft_screenshot", "notify_request_number"):
        return True
    if key == "screenshot_scope":
        return str(new) in SCREENSHOT_SCOPES  # what the screenshot covers; same masking either way
    # attachment_dir, credential_store, chromium_path, proxy, no_sandbox, ignore_https_errors
    return False


# ---------------- attachments ----------------


class AttachmentRejected(ValueError):
    """The file is outside the allowed folder, too big, or of an unsupported type."""


def validate_attachment(raw_path: str, settings: Settings | None = None, purpose: str = "upload") -> Path:
    """Require a regular file (not a symlink) inside the attachment folder, of an allowed type and size.

    purpose "upload": portal file types only; "parse": also plain-text receipts.
    """
    s = settings or load_settings()
    root = s.attachment_root()
    given = Path(raw_path).expanduser()
    if not given.is_absolute():
        given = root / given
    # Any symlink on the way (the file or a folder under the inbox) is refused outright.
    probe = Path(os.path.abspath(given))
    while True:
        if probe.is_symlink():
            raise AttachmentRejected("קישורים סימבוליים (symlink) אינם מותרים כקבצים מצורפים.")
        if probe == root or probe.parent == probe or not probe.is_relative_to(root):
            break
        probe = probe.parent
    path = given.resolve()
    if not path.is_relative_to(root):
        raise AttachmentRejected(
            f"הקובץ מחוץ לתיקיית הקבצים המותרת ({root}). העתק אותו לשם או שנה את attachment_dir ב-shikum-mcp init."
        )
    for protected in protected_paths():
        if path == protected or path.is_relative_to(protected):
            raise AttachmentRejected("קבצי ההגדרות, פרטי ההתחברות והמצב של shikum-mcp אינם מותרים כקבצים מצורפים.")
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    allowed = UPLOAD_EXTENSIONS if purpose == "upload" else PARSE_EXTENSIONS
    if path.suffix.lower() not in allowed:
        raise AttachmentRejected(f"סוג קובץ לא נתמך: {path.suffix or '(ללא סיומת)'}")
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > s.max_file_mb:
        raise AttachmentRejected(f"הקובץ גדול מדי ({size_mb:.1f}MB, מותר עד {s.max_file_mb:g}MB).")
    return path
