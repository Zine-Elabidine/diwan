"""The slash commands, written once for both front-ends. A command acts on the Session and
returns a Reply; the front-end shows it its own way and carries out the reply's effect
(quitting, showing reasoning, redrawing after /new). /help is generated from this list."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from tarjuman import TarjumanError

from . import mcp, memory, skills
from .models import listing
from .present import fmt_notes, fmt_usage, plan_detail
from .session import Session

Effect = Literal["exit", "think", "new", "model", "compact", "rewind"]


@dataclass
class Reply:
    text: str = ""
    kind: Literal["note", "error", "block"] = "note"   # block: belongs in the transcript
    effect: Effect | None = None


@dataclass(frozen=True)
class Command:
    name: str
    args: str
    help: str
    run: Callable[[Session, str], Reply]
    busy_ok: Callable[[str], bool] = lambda rest: True   # may it run while the agent works?
    aliases: tuple[str, ...] = ()


def _model(s: Session, rest: str) -> Reply:
    if not rest:
        return Reply(s.describe())
    s.switch(rest)
    return Reply(s.describe(), effect="model")


def _compact(s: Session, rest: str) -> Reply:
    if rest in ("on", "off"):
        s.agent.limits.summaries = rest == "on"
        return Reply(f"automatic summaries {rest}")
    if rest:
        return Reply("usage: /compact [on|off]", "error")
    return Reply(effect="compact")   # the front-end runs it, off its UI thread


def _rewind(s: Session, rest: str) -> Reply:
    if rest and not rest.isdigit():
        return Reply("usage: /rewind [n]", "error")
    text = s.rewind(int(rest or 1))
    if text is None:
        return Reply("nothing to go back to", "error")
    # the front-end redraws and puts the message back in the input to edit
    return Reply(text, effect="rewind")


def _mcp(s: Session, rest: str) -> Reply:
    if rest not in ("", "reload"):
        return Reply("usage: /mcp [reload]", "error")
    if rest == "reload" and mcp.current is not None:
        mcp.current.reload()
        mcp.current.wait()   # so the list below shows how the servers came up
    return Reply(mcp.describe(mcp.current), "block")


def _usage(s: Session, rest: str) -> Reply:
    """Tokens, then the plan's windows when the provider reports them, else the cost."""
    plan = getattr(s.agent.provider, "limits", None)
    body = fmt_usage(s.agent.total, cost=plan is None)
    return Reply(f"{body}\n{plan_detail(plan)}", "block") if plan is not None else Reply(body)


def _new(s: Session, rest: str) -> Reply:
    log = s.new()
    return Reply(f"new session {log.id}", effect="new")


COMMANDS = [
    Command("model", "[provider:]<id>", "switch model mid-conversation, even across providers "
            "(anthropic:claude-sonnet-5-5, openrouter:z-ai/glm-5.3-flash)", _model,
            busy_ok=lambda rest: not rest),
    Command("models", "[provider] [text]", "models in the catalog, cheapest first",
            lambda s, rest: Reply("\n".join(listing(rest, s.ref.provider)), "block")),
    Command("think", "", "show or hide the model's reasoning",
            lambda s, rest: Reply(effect="think")),
    Command("notes", "", "the model's notes: decisions, rejected approaches, progress",
            lambda s, rest: Reply(fmt_notes(s.agent.context_manager.notes()), "block")),
    Command("compact", "[on|off]", "summarize the oldest messages now; on/off: automatic "
            "summaries when the context fills", _compact, busy_ok=lambda rest: rest in ("on", "off")),
    Command("skills", "", "skills (.diwan/skills, .claude/skills)",
            lambda s, rest: Reply(skills.describe(skills.current), "block")),
    Command("memory", "", "this project's memory",
            lambda s, rest: Reply(memory.describe(memory.current), "block")),
    Command("mcp", "[reload]", "MCP servers and their tools (from ~/.diwan/mcp.json); reload: "
            "read the file again now (it is also read when it changes)", _mcp,
            busy_ok=lambda rest: True),
    Command("usage", "", "tokens, and the plan's windows (or the session cost)",
            _usage, aliases=("cost",)),
    Command("rewind", "[n]", "go back to before your last message (or the n-th last) to edit "
            "it; the log keeps the old branch", _rewind, busy_ok=lambda rest: False),
    Command("new", "", "start a new session", _new, busy_ok=lambda rest: False),
    Command("exit", "", "quit", lambda s, rest: Reply(effect="exit"), aliases=("quit",)),
    Command("help", "", "this list", lambda s, rest: Reply(help_text(), "block")),
]
_BY_NAME = {n: c for c in COMMANDS for n in (c.name, *c.aliases)}


def run(session: Session, text: str, busy: bool = False) -> Reply:
    """Run `/name args`. `busy`: the agent is working, so commands that change the
    conversation are refused."""
    name, _, rest = text.removeprefix("/").partition(" ")
    rest = rest.strip()
    cmd = _BY_NAME.get(name)
    if cmd is None:
        return Reply(f"unknown command /{name} (/help)", "error")
    if busy and not cmd.busy_ok(rest):
        return Reply("Stop the agent first.", "error")
    try:
        return cmd.run(session, rest)
    except TarjumanError as e:
        return Reply(str(e), "error")


def help_text() -> str:
    rows = [(f"/{c.name} {c.args}".rstrip(), c.help) for c in COMMANDS]
    width = max(len(left) for left, _ in rows)
    return "\n".join(f"{left:<{width}}  {right}" for left, right in rows)
