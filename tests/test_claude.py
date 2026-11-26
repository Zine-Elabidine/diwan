"""The claude-code provider in Diwan: credential lookup, refusals, picker, prompt, and the
places that must never read the credential file."""

import json
import time

import pytest
from tarjuman import TarjumanError

from diwan import claude
from diwan.models import DEFAULT_MODELS, Ref, Router, choices
from diwan.paths import Access, PathPolicy
from diwan.prompt import system_prompt
from diwan.sandbox import Sandbox


def profile(tmp_path, **oauth):
    d = tmp_path / "profile"
    d.mkdir(exist_ok=True)
    data = {"claudeAiOauth": {"accessToken": "tok", "expiresAt": int((time.time() + 3600) * 1000),
                              **oauth}}
    (d / ".credentials.json").write_text(json.dumps(data), encoding="utf-8")
    return d


def use(monkeypatch, d):
    monkeypatch.setenv("DIWAN_CLAUDE_CONFIG_DIR", str(d))


def test_the_folder_is_chosen_by_env_var_then_default(tmp_path, monkeypatch):
    monkeypatch.delenv("DIWAN_CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert claude.config_dir().name == ".claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "a"))
    assert claude.config_dir() == (tmp_path / "a").resolve()
    monkeypatch.setenv("DIWAN_CLAUDE_CONFIG_DIR", str(tmp_path / "b"))
    assert claude.config_dir() == (tmp_path / "b").resolve()   # Diwan's own name wins


def test_a_usable_profile(tmp_path, monkeypatch):
    use(monkeypatch, profile(tmp_path))
    assert claude.problem() is None
    assert claude.token() == "tok"


def test_missing_file_names_the_path_and_the_variable(tmp_path, monkeypatch):
    use(monkeypatch, tmp_path / "nope")
    why = claude.problem()
    assert "no Claude Code credentials at" in why and "DIWAN_CLAUDE_CONFIG_DIR" in why
    with pytest.raises(TarjumanError):
        claude.token()


def test_an_ended_login_is_reported(tmp_path, monkeypatch):
    use(monkeypatch, profile(tmp_path, loginEnded="time_limit"))
    assert "has ended" in claude.problem()


def test_an_expired_token_is_reported_not_renewed(tmp_path, monkeypatch):
    use(monkeypatch, profile(tmp_path, expiresAt=1_000_000_000_000))
    why = claude.problem()
    assert "expired at" in why and "run claude once" in why
    with pytest.raises(TarjumanError):
        claude.token()


def test_a_file_without_the_login_is_refused(tmp_path, monkeypatch):
    d = tmp_path / "empty"
    d.mkdir()
    (d / ".credentials.json").write_text('{"mcpOAuth": {}}', encoding="utf-8")
    use(monkeypatch, d)
    assert "no Claude Code login" in claude.problem()


def test_both_folders_are_protected(tmp_path, monkeypatch):
    use(monkeypatch, tmp_path / "custom")
    files = claude.credential_files()
    assert (tmp_path / "custom" / ".credentials.json").resolve() in files
    assert len(files) == 2   # the configured one and ~/.claude


def test_the_router_refuses_an_unusable_profile(tmp_path, monkeypatch):
    use(monkeypatch, tmp_path / "nope")
    with pytest.raises(TarjumanError, match="no Claude Code credentials"):
        Router("claude-code").client(claude.PROVIDER)


def test_the_router_refuses_a_base_url_for_this_token(tmp_path, monkeypatch):
    use(monkeypatch, profile(tmp_path))
    r = Router("claude-code", "http://elsewhere.test")
    with pytest.raises(TarjumanError, match="--base-url"):
        r.client(claude.PROVIDER)


def test_the_router_builds_the_client_from_the_row(tmp_path, monkeypatch):
    use(monkeypatch, profile(tmp_path))
    p = Router("claude-code").client(claude.PROVIDER)
    assert p.endpoint == "/v1/messages?beta=true"
    assert p.headers({})["authorization"] == "Bearer tok"


def test_the_picker_hides_a_dead_connection(tmp_path, monkeypatch):
    use(monkeypatch, tmp_path / "nope")
    current = Ref("openrouter", "deepseek/deepseek-v4-flash")
    assert not [m for m in choices(current) if m.startswith("claude-code:")]
    use(monkeypatch, profile(tmp_path))
    offered = choices(current)
    assert f"claude-code:{DEFAULT_MODELS['claude-code']}" in offered
    assert {"claude-code:claude-opus-5-5", "claude-code:claude-sonnet-5-5",
            "claude-code:claude-haiku-4-5"} <= set(offered)


@pytest.mark.parametrize("raw", [b"[]", b"null", b'"text"', b"\xff\xfe\x00bad"])
def test_malformed_profile_data_never_breaks_another_picker(tmp_path, monkeypatch, raw):
    d = tmp_path / "bad"
    d.mkdir()
    (d / ".credentials.json").write_bytes(raw)
    use(monkeypatch, d)
    assert claude.problem()                     # a sentence, not an exception
    assert choices(Ref("openrouter", "m"))      # other providers still offer models
    with pytest.raises(TarjumanError):
        Router("claude-code").client(claude.PROVIDER)


def test_the_prompt_is_diwans_own():
    """The client's identity is a separate first block the provider adds (tarjuman's
    system_prefix); folding it into this string makes the API refuse the request."""
    text = system_prompt(__import__("pathlib").Path("."), "m", claude.PROVIDER)
    assert "You are Claude Code" not in text
    assert text.startswith("You are Diwan")


def test_file_tools_cannot_read_the_credential_even_through_a_symlink(tmp_path, monkeypatch):
    d = profile(tmp_path)
    use(monkeypatch, d)
    project = tmp_path / "project"
    project.mkdir()
    policy = PathPolicy(project)
    real = d / ".credentials.json"
    assert policy.check(str(real), write=False) is Access.DENIED
    link = project / "creds"
    link.symlink_to(real)
    assert policy.check(str(link), write=False) is Access.DENIED


def test_the_sandbox_hides_the_credential_file_only(tmp_path, monkeypatch):
    d = profile(tmp_path)
    use(monkeypatch, d)
    argv = Sandbox(tmp_path, tmp_path).wrap(["true"])
    joined = " ".join(argv)
    assert str(d / ".credentials.json") in joined
    # the folder itself stays usable: a `claude` started from the bash tool still works
    assert f"--tmpfs {d} " not in joined
