"""Prepare private Docker credentials without installing application dependencies."""

import os
import secrets
import shutil
import subprocess
from pathlib import Path


def _restrict_windows_acl(path: Path, *, is_dir: bool) -> None:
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
        subprocess.run(
            [icacls, str(path), "/inheritance:r", "/grant:r", perm],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


if __name__ == "__main__":
    os.umask(0o077)
    folder = Path(__file__).resolve().parent / ".local"
    folder_created = not folder.exists()
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder_created:
        _restrict_windows_acl(folder, is_dir=True)
    path = folder / "compose.env"
    if not path.exists():
        with path.open("x", encoding="utf-8") as handle:
            for name in ("POSTGRES_PASSWORD", "POLICY_KEY", "STREAM_KEY", "REVIEWER_KEY"):
                handle.write(f"{name}={secrets.token_urlsafe(32)}\n")
        if os.name != "nt":
            path.chmod(0o600)
        _restrict_windows_acl(path, is_dir=False)
    print(f"Use the REVIEWER_KEY in {path} to sign in.")
