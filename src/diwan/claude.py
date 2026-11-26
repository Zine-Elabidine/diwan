"""Claude Code credentials: the token the `claude-code` provider runs on.

Diwan never signs in and never refreshes a subscription token: it reads the credential
Claude Code already has. The folder is chosen by DIWAN_CLAUDE_CONFIG_DIR, else
CLAUDE_CONFIG_DIR, else ~/.claude, because one machine can hold several profiles and the
default one is not necessarily a live login.

Refreshing here would rotate the refresh token and kill it for Claude Code itself, so an
expired credential is reported, never renewed.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from tarjuman import TarjumanError, errors

PROVIDER = "claude-code"
# what every request from the real client opens with; Diwan prepends it, then its own prompt
IDENTITY = "You are Claude Code, Anthropic's official CLI for Claude."


def config_dir() -> Path:
    """DIWAN_CLAUDE_CONFIG_DIR, else CLAUDE_CONFIG_DIR, else ~/.claude.

    Diwan's own name comes first on purpose: putting CLAUDE_CONFIG_DIR in ~/.diwan/env
    would leak it into os.environ, and every `claude` the bash tool starts would switch
    profile too."""
    for name in ("DIWAN_CLAUDE_CONFIG_DIR", "CLAUDE_CONFIG_DIR"):
        value = os.environ.get(name)
        if value:
            return Path(value).expanduser().resolve()
    return (Path.home() / ".claude").resolve()


def credential_file() -> Path:
    return config_dir() / ".credentials.json"


def credential_files() -> list[Path]:
    """Where a credential may live, for the tools that must not read one. The default
    folder is included even when another one is configured: it may still hold a login."""
    home = Path.home().resolve()
    return list(dict.fromkeys([credential_file(), (home / ".claude" / ".credentials.json")]))


def _oauth() -> dict:
    path = credential_file()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise TarjumanError(
            errors.INVALID_CREDENTIAL,
            f"no Claude Code credentials at {path}; set DIWAN_CLAUDE_CONFIG_DIR to another "
            "account") from None
    except (OSError, ValueError) as e:   # unreadable, or not UTF-8: Claude Code's file, not ours
        raise TarjumanError(errors.INVALID_CREDENTIAL, f"cannot read {path}: {e}") from None
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if not isinstance(oauth, dict):
        raise TarjumanError(errors.INVALID_CREDENTIAL, f"no Claude Code login in {path}")
    return oauth


def _problem(path: Path, oauth: dict) -> str | None:
    if oauth.get("loginEnded"):
        return (f"the login in {path} has ended ({oauth['loginEnded']}); sign in again with "
                "claude, or point DIWAN_CLAUDE_CONFIG_DIR at another account")
    if not oauth.get("accessToken"):
        return f"no access token in {path}; run claude once to sign in"
    expires = oauth.get("expiresAt")
    if isinstance(expires, (int, float)) and expires / 1000 <= time.time():
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(expires / 1000))
        return (f"the Claude Code access token in {path} expired at {when}; run claude "
                "once to renew it")
    return None


def problem() -> str | None:
    """None when the credential is usable, else one sentence saying why not."""
    try:
        return _problem(credential_file(), _oauth())
    except TarjumanError as e:
        return str(e)


def token() -> str:
    """The access token, read again for every request: Claude Code renews the file itself,
    so a session that outlives one token picks up the next one without a restart."""
    path = credential_file()
    oauth = _oauth()
    why = _problem(path, oauth)
    if why:
        raise TarjumanError(errors.INVALID_CREDENTIAL, why)
    return oauth["accessToken"]
