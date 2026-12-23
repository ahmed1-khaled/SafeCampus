"""Local configuration is generated once, outside source control."""

import logging
import os
import re
import secrets
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy.engine import make_url

LOG = logging.getLogger("uvicorn.error")
ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
KEYS = LOCAL / "keys.env"


def _restrict_windows_acl(path: Path, *, is_dir: bool) -> None:
    """Narrow NTFS ACLs on newly created local secrets to the current Windows user."""
    if os.name != "nt":
        return
    icacls = shutil.which("icacls")
    whoami = shutil.which("whoami")
    if not icacls or not whoami:
        return
    try:
        who = subprocess.run(
            [whoami, "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        parts = [p.strip().strip('"') for p in who.stdout.strip().split(",")]
        sid = parts[-1] if parts else ""
        if who.returncode != 0 or not sid.startswith("S-1-"):
            return
        perm = f"*{sid}:(OI)(CI)F" if is_dir else f"*{sid}:F"
        res = subprocess.run(
            [icacls, str(path), "/inheritance:r", "/grant:r", perm],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode != 0:
            LOG.warning("Could not restrict Windows ACL on %s; verify permissions manually.", path.name)
    except (OSError, subprocess.SubprocessError):
        LOG.warning("Could not restrict Windows ACL on %s; verify permissions manually.", path.name)


def prepare_local_keys() -> Path:
    local_created = not LOCAL.exists()
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    if local_created:
        _restrict_windows_acl(LOCAL, is_dir=True)
    if not KEYS.exists():
        # Exclusive creation avoids clobbering a teammate's keys on restart.
        with KEYS.open("x", encoding="utf-8") as f:
            KEYS.chmod(0o600)
            for role in ("POLICY", "STREAM", "REVIEWER"):
                f.write(f"{role}_KEY={secrets.token_urlsafe(32)}\n")
        _restrict_windows_acl(KEYS, is_dir=False)
    return KEYS


def _parse_int(values: dict[str, str | None], name: str, default: int, low: int, high: int) -> int:
    raw = values.get(name)
    if raw is None or raw == "":
        return default
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer between {low} and {high}.") from exc
    if not low <= parsed <= high:
        raise ValueError(f"{name} must be between {low} and {high}.")
    return parsed


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    policy_key: str = field(repr=False)
    stream_key: str = field(repr=False)
    reviewers: dict[str, str] = field(repr=False)
    retention_hours: int = 24
    heartbeat_seconds: int = 30
    secure_cookie: bool = False
    docs: bool = True
    auth_max_failures: int = 10
    auth_window_seconds: int = 300
    auth_block_seconds: int = 60

    def __post_init__(self):
        if make_url(self.database_url).drivername not in {"sqlite", "postgresql+psycopg"}:
            raise ValueError("Use sqlite or postgresql+psycopg.")
        if not self.reviewers or not all(
            re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", code) for code in self.reviewers
        ):
            raise ValueError("Set a short anonymous operator code for each reviewer.")
        keys = [self.policy_key, self.stream_key, *self.reviewers.values()]
        if len(set(keys)) != len(keys) or not all(
            re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", k) for k in keys
        ):
            raise ValueError("Configure distinct random keys of at least 32 URL-safe characters.")
        if not 1 <= self.retention_hours <= 720 or not 5 <= self.heartbeat_seconds <= 600:
            raise ValueError("Invalid retention or heartbeat interval.")
        if (
            not 1 <= self.auth_max_failures <= 1000
            or not 10 <= self.auth_window_seconds <= 3600
            or not 5 <= self.auth_block_seconds <= 3600
        ):
            raise ValueError("Invalid authentication rate-limit settings.")


def load_settings(*, local: bool = False) -> Settings:
    if local:
        values = dotenv_values(prepare_local_keys(), interpolate=False)
        url = "sqlite:///" + (LOCAL / "alerts.sqlite3").as_posix()
    else:
        values = {**dotenv_values(ROOT / ".env", interpolate=False), **os.environ}
        url = values.get("DATABASE_URL", "")
        if not url:
            raise ValueError("Set DATABASE_URL before starting the network service.")
    reviewers = {values.get("REVIEWER_CODE") or "operator": values.get("REVIEWER_KEY") or ""}
    for name, token in values.items():
        if name.startswith("EXTRA_REVIEWER_"):
            code = name.removeprefix("EXTRA_REVIEWER_")
            if code in reviewers:
                raise ValueError("Duplicate reviewer code.")
            reviewers[code] = token or ""
    return Settings(
        database_url=url,
        policy_key=values.get("POLICY_KEY") or "",
        stream_key=values.get("STREAM_KEY") or "",
        reviewers=reviewers,
        retention_hours=_parse_int(values, "RETENTION_HOURS", 24, 1, 720),
        heartbeat_seconds=_parse_int(values, "HEARTBEAT_SECONDS", 30, 5, 600),
        secure_cookie=not local and values.get("SECURE_COOKIE", "1") != "0",
        docs=local or values.get("ENABLE_DOCS") == "1",
        auth_max_failures=_parse_int(values, "AUTH_MAX_FAILURES", 10, 1, 1000),
        auth_window_seconds=_parse_int(values, "AUTH_WINDOW_SECONDS", 300, 10, 3600),
        auth_block_seconds=_parse_int(values, "AUTH_BLOCK_SECONDS", 60, 5, 3600),
    )
