# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Update checks against this fork's own git repository.

Releases are plain commits, so "newer" means the repository's default branch
points at a commit other than the installed one. Going through ``git`` rather
than HTTP lets the check use the credentials a private repository needs.
"""

import logging
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version as installed_version
from pathlib import Path
from typing import Optional

import typer

from colab_cli.common import state
from colab_cli.state import Settings

PACKAGE_NAME = "google-colab-cli"
_BACKGROUND_TIMEOUT_SEC = 5
_EXPLICIT_TIMEOUT_SEC = 60
_DISABLE_HINT = (
    '[colab] To silence this check, set "enable_update_check": false in '
    "~/.config/colab-cli/settings.json"
)

logger = logging.getLogger(__name__)


def is_self_install_supported() -> bool:
    """Return True if self-install (--install) is supported on the current platform."""
    return platform.system() in ("Linux", "Darwin")


def get_app_version() -> str:
    """Return the installed package version, falling back to the git short hash."""
    try:
        return installed_version(PACKAGE_NAME)
    except PackageNotFoundError:
        pass

    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
        ).strip()
    except Exception:
        return "unknown"


def _checkout_root() -> Optional[Path]:
    """Return the git checkout this module runs from, or None when installed."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / ".git").exists() else None


def _checkout_git(root: Path, *args: str) -> Optional[str]:
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), *args],
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def get_app_commit() -> Optional[str]:
    """Return the (possibly abbreviated) commit of the running code, if known.

    Builds without a release tag carry it in the version: ``0.1.dev1+g1a2b3c4``.
    """
    root = _checkout_root()
    if root:
        return _checkout_git(root, "rev-parse", "HEAD")
    match = re.search(r"\+g([0-9a-f]{7,40})", get_app_version())
    return match[1] if match else None


def _fetch_latest_commit(repo: str, quiet: bool) -> Optional[str]:
    """Return the commit at the tip of ``repo``, or None if it can't be read.

    A quiet check must never prompt. stdin is always detached because it may
    hold code piped to the command being run.
    """
    env = dict(os.environ)
    if quiet:
        env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="", SSH_ASKPASS="")
        env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    try:
        result = subprocess.run(
            ["git", "ls-remote", "--", repo, "HEAD"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if quiet else None,
            encoding="utf-8",
            env=env,
            timeout=_BACKGROUND_TIMEOUT_SEC if quiet else _EXPLICIT_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.debug("Update check failed: %s", e)
        return None
    match = re.match(r"[0-9a-f]{40,64}\b", result.stdout)
    return match[0] if result.returncode == 0 and match else None


def has_update(latest: Optional[str], current: Optional[str]) -> bool:
    """Whether ``latest`` is a commit the running code doesn't have.

    A checkout that already contains ``latest`` is level with it or ahead.
    """
    if not latest or not current or latest.startswith(current):
        return False
    root = _checkout_root()
    if root is None:
        return True
    return _checkout_git(root, "cat-file", "-e", f"{latest}^{{commit}}") is None


def _install_command(repo: str) -> list[str]:
    source = f"git+{repo}"
    if "/uv/tools/" in (sys.executable or "").replace("\\", "/").lower():
        return ["uv", "tool", "install", "--reinstall", source]
    return [sys.executable, "-m", "pip", "install", "--upgrade", source]


def announce_upgrade(latest: str, current: str, *, show_disable_hint: bool) -> None:
    """Print the upgrade banner, with an opt-out hint when it was unsolicited."""
    typer.echo(
        f"\n[colab] A newer Colab CLI is available: {latest[:7]} (current: {current[:7]})"
    )
    if _checkout_root():
        typer.echo("[colab] Run 'git pull' in the source checkout to update.")
    else:
        typer.echo("[colab] Run 'colab update --install' to update.")
    if show_disable_hint:
        typer.echo(_DISABLE_HINT)
    typer.echo("")


def check_for_updates(quiet: bool = False) -> bool:
    """Check the repository, print the outcome, and report if an update exists.

    ``quiet`` marks the daily background check: it only prints an available
    update. The attempt is recorded even when it fails, so an unreachable
    repository costs at most one try a day.
    """
    settings = state.settings_store.load()
    current = get_app_commit()
    latest = _fetch_latest_commit(settings.update_repo, quiet)
    settings.last_check = datetime.now(timezone.utc)
    if latest:
        settings.latest_commit = latest
    try:
        state.settings_store.save(settings)
    except Exception:
        logger.debug("Failed to persist update check settings", exc_info=True)

    if has_update(latest, current):
        announce_upgrade(latest, current, show_disable_hint=quiet)
        return True
    if quiet:
        return False
    if latest is None:
        typer.echo(
            f"[colab] Could not check {settings.update_repo} for updates. If the "
            "repository is private, git needs saved credentials for it.",
            err=True,
        )
    elif current is None:
        typer.echo(
            f"[colab] The latest commit is {latest[:7]}, but the installed one is "
            f"unknown (version: {get_app_version()})."
        )
    else:
        typer.echo(f"[colab] Colab CLI is up to date (commit: {current[:7]}).")
    return False


def _is_throttled(settings: Settings, *, now: Optional[datetime] = None) -> bool:
    """True if the once-per-day fetch should be skipped."""
    if settings.last_check is None:
        return False
    now = now or datetime.now(timezone.utc)
    return (now - settings.last_check).days < 1


def run_background_check() -> None:
    """Entry point for the global CLI callback.

    Fetches at most once a day and otherwise repeats the last known result.
    """
    settings = state.settings_store.load()
    if not settings.enable_update_check:
        return
    if not _is_throttled(settings):
        check_for_updates(quiet=True)
    elif settings.latest_commit:
        current = get_app_commit()
        if has_update(settings.latest_commit, current):
            announce_upgrade(settings.latest_commit, current, show_disable_hint=True)


def self_install() -> None:
    """Upgrade the CLI in place from the repository."""
    if _checkout_root():
        typer.echo(
            "[colab] Running from a source checkout; run 'git pull' there instead.",
            err=True,
        )
        raise typer.Exit(code=1)
    cmd = _install_command(state.settings_store.load().update_repo)
    typer.echo(f"[colab] Running: {' '.join(cmd)}")
    result = subprocess.run(cmd)
    if result.returncode != 0:
        raise typer.Exit(code=result.returncode)
