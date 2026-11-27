"""The full-screen terminal app: one session (DiwanApp), or several tiled in rooms (room.py).
A session's agent runs in a worker thread; its events are handed to the app thread, which
draws them. An approval is a question shown in the chat, under the call; the agent thread
waits for its answer."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any, ClassVar

from rich.text import Text as RText
from tarjuman import (BlockEnd, BlockStart, Finish, ReasoningDelta, TextDelta,
                      ToolCall, ToolResult)
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message as TMessage
from textual.screen import ModalScreen
from textual.widgets import Collapsible, Markdown, Select, Static, TextArea, Tree

from . import __version__, commands
from .agent import Agent
from .events import (ChildEvent, ContextCleared, ContextSummarized, Retrying, StateChanged, ToolFinished,
                     ToolStarted, TurnEnded, UIEvent, UserAdded)
from .log import Log
from .models import Ref, Router, choices
from .diff import Change, change
from .diffview import DiffView
from .present import (child_line, fmt_context, fmt_cost, fmt_plan, fmt_tokens, fmt_usage, short,
                      summarize_call, turn_mark)
from .session import Approvals, Session
from .theme import ink
from .themeui import ThemedApp
from .tools import Tool

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
PREVIEW_LINES = 8

KEYS = "Enter sends · Ctrl+J new line · Esc stops the agent · Ctrl+T reasoning · Ctrl+Q quits"


# --- widgets ------------------------------------------------------------------------------------

class Prompt(TextArea):
    """Multi-line input: Enter sends, Ctrl+J (or Shift+Enter where the terminal supports it)
    adds a line."""

    class Submitted(TMessage):
        def __init__(self, text: str):
            super().__init__()
            self.text = text

    async def _on_key(self, event) -> None:
        if event.key == "enter":
            event.prevent_default()
            event.stop()
            text = self.text.strip()
            if text:
                self.post_message(self.Submitted(text))
                self.clear()
            return
        if event.key in ("ctrl+j", "shift+enter"):
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return
        await super()._on_key(event)


class UserMsg(Static):
    pass


class Footer(Static):
    pass


class ToolView(Vertical):
    """One tool call: a header line, then its output (long output collapses). A `write` or
    `edit` shows its diff instead, kept in the chat after it is applied."""

    def __init__(self, call: ToolCall, change: Change | None = None):
        super().__init__(classes="tool")
        self.call, self.change = call, change
        self.header = Static(self._title("…", "dim"))
        self.question: Approval | None = None   # set before mounting: drawn under the diff

    def _title(self, mark: str, style: str) -> RText:
        t = RText()
        t.append(f"{mark} ", style=style)
        if self.change is not None:
            verb = "Create" if self.change.created else "Update" if self.call.name == "edit" else "Write"
            t.append(verb, style="bold")
            t.append(f"({self.change.path})", style=self._color("primary"))
            return t
        t.append(self.call.name, style="bold")
        t.append(f"  {summarize_call(self.call)}")
        return t

    def _color(self, name: str) -> str:
        return getattr(self.app.current_theme, name, None) or "default" if self.is_attached else "default"

    def compose(self) -> ComposeResult:
        yield self.header
        if self.change is not None:
            yield DiffView(self.change)
        if self.question is not None:
            yield self.question

    def on_mount(self) -> None:
        self.header.update(self._title("…", self._color("secondary")))

    def finish(self, result: ToolResult) -> None:
        self.header.update(self._title("✗" if result.is_error else "✓",
                                       self._color("error" if result.is_error else "success")))
        if self.change is not None and not result.is_error:
            return   # the diff says what happened
        lines = [short(line) for line in (result.text.splitlines() or [""])]
        style = "red" if result.is_error else "dim"
        head = RText("\n".join(line[:300] for line in lines[:PREVIEW_LINES]), style=style)
        self.mount(Static(head, classes="tool-out"))
        if len(lines) > PREVIEW_LINES:
            rest = Static(RText("\n".join(line[:300] for line in lines[PREVIEW_LINES:]), style=style),
                          classes="tool-out")
            self.mount(Collapsible(rest, title=f"{len(lines) - PREVIEW_LINES} more lines",
                                   collapsed=True, classes="more"))


class Approval(Vertical, can_focus=True):
    """The question under a tool call that needs your OK, inline in the chat (no pop-up):
    numbered choices, picked with the number, the arrows and Enter, or y / a / n; Esc says no."""

    DEFAULT_CSS = """
    Approval { height: auto; margin: 1 0 0 2; padding: 0 1; border: round $warning; }
    Approval:focus { border: round $warning; background: $boost; }
    Approval .question { text-style: bold; }
    Approval .choice { color: $foreground; }
    Approval .choice.picked { color: $warning; text-style: bold; }
    Approval .hint { color: $text-muted; }
    """
    BINDINGS: ClassVar = [
        Binding("1,y", "answer('yes')", show=False), Binding("2,a", "answer('always')", show=False),
        Binding("3,n", "answer('no')", show=False), Binding("up", "step(-1)", show=False),
        Binding("down", "step(1)", show=False), Binding("enter", "choose", show=False),
    ]

    def __init__(self, call: ToolCall, outside: bool, change: Change | None,
                 on_answer: Callable[[str], None]):
        super().__init__()
        self.call, self.outside, self.on_answer = call, outside, on_answer
        if change is not None:
            what = ("create" if change.created else
                    "overwrite" if call.name == "write" else "make this edit to")
            self.question = f"Do you want to {what} {change.path}?"
        elif call.name == "bash":
            self.question = "Do you want to run this command?"
        else:
            self.question = f"Allow {call.name}?"
        if outside:
            self.question += "  (outside the project)"
        self.choices = [("yes", "Yes")]
        if not outside:
            self.choices.append(("always", f"Yes, and don't ask again for {call.name} in this session"))
        self.choices.append(("no", "No"))
        self.picked = 0
        self.done = False

    def compose(self) -> ComposeResult:
        yield Static(self.question, classes="question", markup=False)
        for i in range(len(self.choices)):
            yield Static(classes="choice", markup=False, id=f"choice-{i}")
        yield Static("↑↓ Enter · or press the number · Esc says no", classes="hint")

    def on_mount(self) -> None:
        self._draw()

    def _draw(self) -> None:
        for i, (_, label) in enumerate(self.choices):
            box = self.query_one(f"#choice-{i}", Static)
            box.update(f"{'❯' if i == self.picked else ' '} {i + 1}. {label}")
            box.set_class(i == self.picked, "picked")

    def action_step(self, d: int) -> None:
        self.picked = (self.picked + d) % len(self.choices)
        self._draw()

    def action_choose(self) -> None:
        self.answer(self.choices[self.picked][0])

    def action_answer(self, value: str) -> None:
        if value == "always" and self.outside:
            return   # not offered for a call that reaches outside the project
        self.answer(value)

    def answer(self, value: str) -> None:
        if self.done:
            return
        self.done = True
        self.on_answer(value)
        self.remove()


# --- one session --------------------------------------------------------------------------------

class SessionPane(Vertical):
    """One conversation on screen: a header with the model picker, the chat, the input and a
    status line. The app shows one; a room tiles several. The agent runs in a worker thread;
    its events are drawn on the app thread; approvals are dialogs the agent thread waits on."""

    DEFAULT_CSS = """
    SessionPane { height: 1fr; width: 1fr; background: $background; }
    SessionPane .top { height: 1; padding: 0 1; background: $surface; color: $dim; }
    SessionPane.tiled .top { display: none; }
    SessionPane .main { height: 1fr; }
    SessionPane .chat { width: 1fr; padding: 0 2; scrollbar-size-vertical: 1; }
    SessionPane .agents { width: 32; border-left: solid $rule; display: none; padding: 0 1; }
    SessionPane .agents.shown { display: block; }
    UserMsg { margin: 1 0 0 0; padding: 0 1; color: $foreground; background: $boost;
              border-left: outer $accent; }
    SessionPane Markdown { margin: 1 0 0 0; padding: 0; }
    SessionPane Markdown > *:last-child { margin-bottom: 0; }
    /* inline `code`: the theme's blue, no background (like Claude Code), not the warning yellow */
    SessionPane MarkdownBlock:dark > .code_inline, SessionPane MarkdownBlock:light > .code_inline {
        background: transparent !important; color: $accent !important;
    }
    .tool { height: auto; margin: 1 0 0 0; }
    .tool-out { padding: 0 0 0 2; color: $dim; }
    .more { padding: 0 0 0 1; border: none; background: transparent; }
    .reasoning { margin: 1 0 0 0; padding: 0; border: none; background: transparent; color: $dim; }
    Footer { color: $dim; margin: 1 0 0 0; }
    .notice { color: $warning; margin: 1 0 0 0; }
    SessionPane Prompt { height: auto; max-height: 10; min-height: 1; margin: 1 2 0 2; padding: 0 1;
                         border: none; border-left: outer $rule; background: $surface; }
    SessionPane Prompt:focus { border-left: outer $accent; }
    SessionPane .bottom { height: 1; margin: 0 2 0 2; }
    SessionPane .status { width: 1fr; height: 1; color: $dim; }
    SessionPane .model { width: auto; min-width: 20; max-width: 46; height: 1; }
    SessionPane .model > SelectCurrent { background: transparent; color: $dim; border: none; }
    SessionPane .model:focus > SelectCurrent { color: $accent; }
    """

    class Closed(TMessage):
        """The user closed this session (/exit)."""

        def __init__(self, pane: SessionPane):
            super().__init__()
            self.pane = pane

    def __init__(self, make_agent: Callable[[Log, Ref], Agent], log: Log, cwd: Path,
                 router: Router, ref: Ref, *, approvals: Approvals | None = None,
                 show_reasoning: bool = False, first_prompt: str | None = None,
                 prompt_id: str | None = None):
        """prompt_id: an id for the input (the one-session app has one; a room's tiles don't,
        and show less: the room shows which session and model each is)."""
        super().__init__(classes="" if prompt_id else "tiled")
        self.cwd = cwd
        self.show_reasoning = show_reasoning
        self.first_prompt = first_prompt
        self.prompt_id = prompt_id

        def wired(lg: Log, at: Ref) -> Agent:   # every agent, the first and after /new
            agent = make_agent(lg, at)
            agent.approve = self._approve_from_thread
            agent.on = self._from_agent
            return agent

        self.session = Session(wired, log, ref, router, cwd, approvals)
        self.running = False
        self.state = "idle"
        self._frame = 0
        self._state_since = time.monotonic()
        self._cur: dict[str, Any] | None = None
        self._tools: dict[str, ToolView] = {}
        self._children: dict[str, tuple[str, str]] = {}   # child agents: id -> (task, state)
        self._pending: set[Future[str]] = set()   # approvals the agent thread is waiting on
        self.approval: Approval | None = None       # the question shown, if one waits

    @property
    def agent(self) -> Agent:
        return self.session.agent

    @property
    def session_log(self) -> Log:
        return self.session.log

    @property
    def ref(self) -> Ref:
        return self.session.ref

    @property
    def label(self) -> str:
        """A short name for this session (tiles, status bars, dialogs): its first message,
        until it has one, the end of its id."""
        first = next((m.text for m in self.session_log.messages() if m.role == "user"), "")
        first = " ".join(first.split())
        if not first:
            return self.session_log.id[-6:]
        return first if len(first) <= 28 else first[:27] + "…"

    # --- layout -----------------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Static(classes="top title")
        with Horizontal(classes="main"):
            yield VerticalScroll(classes="chat")
            yield Tree("agents", classes="agents")
        prompt = Prompt(id=self.prompt_id, soft_wrap=True, show_line_numbers=False, compact=True)
        prompt.placeholder = "Ask Diwan…   / for commands"
        yield prompt
        with Horizontal(classes="bottom"):
            yield Static(classes="status")
            yield Select(_model_options(self.ref), value=str(self.ref),
                         allow_blank=False, compact=True, classes="model")

    def on_mount(self) -> None:
        self.chat = self.query_one(".chat", VerticalScroll)
        self.prompt = self.query_one(Prompt)
        self.status = self.query_one(".status", Static)
        self._update_top()
        self._update_agents()
        self._replay_history()
        self.set_interval(0.1, self._tick)
        self.prompt.focus()
        if self.first_prompt:
            self.submit(self.first_prompt)

    def _from_agent(self, ev: object) -> None:
        """Agent events arrive from its worker thread, except during /model (main thread)."""
        if threading.current_thread() is threading.main_thread():
            self.call_later(self.handle, ev)
        else:
            self.app.call_from_thread(self.handle, ev)

    def _update_top(self) -> None:
        c = ink(self.app.current_theme)
        self.query_one(".title", Static).update(RText.assemble(
            ("diwan ", f"bold {c.accent}"), (f"{__version__} · {self.cwd} · session {self.session_log.id}",
                                             c.dim)))
        picker: Select[str] = self.query_one(".model", Select)
        if picker.value != str(self.ref):
            picker.set_options(_model_options(self.ref))
            picker.value = str(self.ref)

    def _update_agents(self) -> None:
        tree = self.query_one(".agents", Tree)
        tree.clear()
        tree.root.expand()
        main = tree.root.add(f"● main · {self.agent.model.split('/')[-1]} · {self.state}",
                             expand=True)
        for task, state in self._children.values():
            main.add_leaf(f"{'●' if state != 'done' else '○'} {short(task)[:40]} · {state}")

    def _tick(self) -> None:
        self._frame += 1
        c = ink(self.app.current_theme)
        t = RText()
        if self.state in ("thinking", "running"):   # colour only on the marker, the words stay quiet
            secs = int(time.monotonic() - self._state_since)
            t.append(SPINNER[self._frame % len(SPINNER)], style=c.secondary)
            t.append(f" {self.state}", style=c.dim)
            if secs >= 2:
                t.append(f" {secs}s", style=c.dim)
        elif self.state == "waiting":   # the one state that needs you stays loud
            t.append("◆ needs your approval", style=f"bold {c.warning}")
        else:
            t.append("●", style=c.success)
            t.append(" ready", style=c.dim)
        spent = self.agent.total
        total_in = spent.input + spent.cache_read + spent.cache_write
        t.append(f"   {fmt_tokens(total_in)} ↑ {fmt_tokens(spent.output)} ↓", style=c.dim)
        plan = getattr(self.agent.provider, "limits", None)
        if plan is not None:   # a subscription: what is spent is plan usage, not money
            text, style = fmt_plan(plan)
            t.append(f"  {text}", style=style if style != "dim" else c.dim)
        else:
            cost = fmt_cost(spent.cost) if spent.cost is not None else "–"
            t.append(f"  {cost}", style=c.dim)
        ctx, style = fmt_context(self.agent.context_use)
        t.append(f"   {ctx}", style=style if style != "dim" else c.dim)
        if self.prompt_id:
            t.append("   ctrl+t reasoning · F2 theme · /help", style=c.dim)
        self.status.update(t)

    async def _add(self, widget) -> None:
        at_bottom = self.chat.scroll_y >= self.chat.max_scroll_y - 2
        await self.chat.mount(widget)
        if at_bottom:
            self.chat.scroll_end(animate=False)

    def _follow(self) -> None:
        if self.chat.scroll_y >= self.chat.max_scroll_y - 6:
            self.chat.scroll_end(animate=False)

    # --- history ----------------------------------------------------------------------------

    def _replay_history(self) -> None:
        results = {b.call_id: b for m in self.session_log.messages() if m.role == "tool"
                   for b in m.content if isinstance(b, ToolResult)}
        for m in self.session_log.messages():
            if m.role == "user":
                self.chat.mount(UserMsg(RText(m.text)))
            elif m.role == "assistant":
                if m.text.strip():
                    self.chat.mount(Markdown(m.text))
                for c in m.tool_calls:
                    view = ToolView(c, self._change(c, applied=c.id in results))
                    self.chat.mount(view)
                    if c.id in results:
                        view.call_after_refresh(view.finish, results[c.id])
        self.chat.call_after_refresh(self.chat.scroll_end, animate=False)

    # --- input ------------------------------------------------------------------------------

    @on(Prompt.Submitted)
    def _submitted(self, event: Prompt.Submitted) -> None:
        event.stop()
        self.submit(event.text)

    @on(Select.Changed, ".model")
    def _picked(self, event: Select.Changed) -> None:
        event.stop()
        picker: Select[str] = self.query_one(".model", Select)
        if event.value != str(self.ref):
            self.command(f"/model {event.value}")
            if picker.value != str(self.ref):   # refused (busy, missing key): put it back
                picker.value = str(self.ref)

    def submit(self, text: str) -> None:
        if text.startswith("/"):
            self.command(text)
            return
        if self.running:
            self.agent.send(text)   # shown when the model gets it, at the next step
            self.notify("Queued: the model gets it after the current step. Esc stops the turn "
                        "and puts it back here.")
            return
        self.chat.mount(UserMsg(RText(text)))
        self.chat.scroll_end(animate=False)
        self.running = True
        self.run_turn(text)

    def command(self, text: str) -> None:
        reply = commands.run(self.session, text, busy=self.running)
        if reply.effect == "exit":
            self.post_message(self.Closed(self))
            return
        if reply.effect == "think":
            self.action_toggle_think()
        elif reply.effect == "new":
            self.chat.remove_children()
        elif reply.effect == "compact":
            self.running = True
            self.run_compact()
        elif reply.effect == "rewind":
            self.chat.remove_children()
            self._tools.clear()
            self._replay_history()
            self.prompt.text = reply.text   # to edit and send again
            self._update_top()
            return
        if reply.effect in ("new", "model"):
            self._update_top()
            self._update_agents()
        if reply.kind == "block":
            extra = f"\n\n{KEYS}" if text.split(maxsplit=1)[0] == "/help" else ""
            self.chat.mount(Static(RText(reply.text + extra), classes="tool-out"))  # no markup
        elif reply.text:
            self.notify(reply.text, severity="error" if reply.kind == "error" else "information")
        self.chat.scroll_end(animate=False)

    @work(thread=True, exclusive=True)
    def run_turn(self, text: str) -> None:
        reason = None
        try:
            reason = self.agent.turn(text).reason
        finally:
            self.app.call_from_thread(self._turn_done, reason)

    @work(thread=True, exclusive=True)
    def run_compact(self) -> None:
        try:
            self.agent.compact()
        finally:
            self.app.call_from_thread(self._turn_done)

    def _turn_done(self, reason: str | None = None) -> None:
        left = self.agent.take_inbox()   # typed too late for the turn: it starts the next one
        if left and reason == "interrupted":
            # stopped on purpose: nothing starts by itself; the message waits in the input
            self.prompt.text = "\n\n".join([*left, *([self.prompt.text] if self.prompt.text else [])])
            left = []
        if left and self.is_attached:
            text = "\n\n".join(left)
            self.chat.mount(UserMsg(RText(text)))
            self.chat.scroll_end(animate=False)
            self.run_turn(text)
            return
        self.running = False
        if self.app.focused is None or self.app.focused is self.prompt:
            self.prompt.focus()

    # --- approvals --------------------------------------------------------------------------

    def _approve_from_thread(self, call: ToolCall, tool: Tool, outside: bool = False) -> bool:
        """Called on the agent thread: show the dialog on the app thread and wait for it."""
        if self.session.approvals.covers(call, outside):
            return True
        answer: Future[str] = Future()
        self._pending.add(answer)
        try:
            self.app.call_from_thread(self._ask, call, outside, answer)
            result = self._wait(answer)
        finally:
            self._pending.discard(answer)
        return self.session.approvals.answer(call, result, outside)

    def _read(self, path: str) -> str | None:
        """A file's text for a diff, or None (missing, too big, not text)."""
        p = Path(path).expanduser()
        p = p if p.is_absolute() else self.cwd / p
        try:
            if not p.is_file() or p.stat().st_size > 2_000_000:
                return None
            return p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def _change(self, call: ToolCall, applied: bool = False) -> Change | None:
        return change(call, self._read, applied=applied)

    def _ask(self, call: ToolCall, outside: bool, answer: Future[str]) -> None:
        """Show the call (with its diff) in the chat, and the question under it. The view is
        the one ToolStarted would make, so the diff isn't drawn twice."""
        view = self._tools.get(call.id)
        new = view is None
        if view is None:
            view = ToolView(call, self._change(call))
            self._tools[call.id] = view
        here = self.app.focused is None or pane_of(self.app.focused) is self

        def answered(value: str) -> None:
            self.approval = None
            _settle(answer, value)
            if pane_of(self.app.focused) is self or self.app.focused is None:
                self.prompt.focus()

        box = Approval(call, outside, view.change, answered)
        self.approval = box
        if new:
            view.question = box
            self.chat.mount(view)
        else:
            view.mount(box)
        if here:
            self.call_after_refresh(box.focus)
        self.chat.call_after_refresh(self.chat.scroll_end, animate=False)

    def focus_input(self) -> None:
        """Focus what wants you: the question waiting for an answer, else the input."""
        (self.approval or self.prompt).focus()

    def _wait(self, answer: Future[str]) -> str:
        """Wait for the dialog, but never past the pane's life: if it closes (however it
        closes), the answer is "no" and the turn stops, so the worker thread ends."""
        while True:
            try:
                return answer.result(timeout=0.2)
            except TimeoutError:
                if not self.app.is_running or not self.is_attached:
                    self.agent.interrupt()
                    return "no"

    def on_unmount(self) -> None:
        for answer in list(self._pending):
            _settle(answer, "no")
        if self.running:
            self.agent.interrupt()

    # --- agent events (app thread) ----------------------------------------------------------

    async def handle(self, ev: UIEvent) -> None:
        if not self.is_attached:
            return
        if isinstance(ev, StateChanged):
            self.state = ev.state
            self._state_since = time.monotonic()
            self._update_agents()
            return
        if isinstance(ev, BlockStart):
            await self._close_block()
            if ev.kind == "text":
                md = Markdown("")
                await self._add(md)
                self._cur = {"kind": "text", "widget": md, "stream": Markdown.get_stream(md)}
            elif ev.kind == "reasoning":
                body = Static("", classes="reasoning-body")
                box = Collapsible(body, title="Thinking…", collapsed=not self.show_reasoning,
                                  classes="reasoning")
                await self._add(box)
                self._cur = {"kind": "reasoning", "widget": box, "body": body, "text": "",
                             "start": time.monotonic()}
            return
        if isinstance(ev, TextDelta) and self._cur and self._cur["kind"] == "text":
            await self._cur["stream"].write(ev.text)
            self._follow()
            return
        if isinstance(ev, ReasoningDelta) and self._cur and self._cur["kind"] == "reasoning":
            self._cur["text"] += ev.text
            self._cur["body"].update(RText(self._cur["text"], style="dim italic"))
            self._follow()
            return
        if isinstance(ev, BlockEnd | Finish):
            await self._close_block()
            return
        if isinstance(ev, ToolStarted):
            if ev.call.id not in self._tools:
                view = ToolView(ev.call, self._change(ev.call))
                self._tools[ev.call.id] = view
                await self._add(view)
        elif isinstance(ev, ToolFinished):
            view = self._tools.get(ev.call.id)
            if view is None:
                view = ToolView(ev.call, self._change(ev.call, applied=True))
                self._tools[ev.call.id] = view
                await self._add(view)
            view.finish(ev.result)
            self._follow()
        elif isinstance(ev, ContextCleared):
            await self._add(Static(f"↺ {ev.text}; the log keeps them", classes="notice"))
        elif isinstance(ev, ContextSummarized):
            await self._add(Static(f"↺ {ev.text}", classes="notice"))
        elif isinstance(ev, ChildEvent):
            e = ev.event
            if isinstance(e, StateChanged | TurnEnded):
                state = e.state if isinstance(e, StateChanged) else "done"
                self._children[ev.id] = (ev.task, state)
                self._update_agents()
            line = child_line(ev)
            if line:
                await self._add(Static(RText(f"  {line}"), classes="notice"))
        elif isinstance(ev, UserAdded):
            await self._close_block()
            await self._add(UserMsg(RText(ev.text)))
        elif isinstance(ev, Retrying):
            await self._add(Static(f"{ev.error.code}, retrying in {ev.wait:.0f}s "
                                   f"(attempt {ev.attempt})", classes="notice"))
        elif isinstance(ev, TurnEnded):
            await self._close_block()
            c = ink(self.app.current_theme)
            text, style = turn_mark(ev.reason)
            style = {"green": c.success, "yellow": c.warning, "red": c.error}.get(style, style)
            t = RText.assemble((text, style), (f"  {ev.steps} step{'s' if ev.steps != 1 else ''} · "
                                               f"{fmt_usage(ev.usage)}", c.dim))
            if ev.error:
                t.append(f"\n{ev.error}", style=c.error)
            await self._add(Footer(t))

    async def _close_block(self) -> None:
        cur, self._cur = self._cur, None
        if not cur:
            return
        if cur["kind"] == "text":
            await cur["stream"].stop()
        elif cur["kind"] == "reasoning":
            secs = time.monotonic() - cur["start"]
            cur["widget"].title = f"Thought for {secs:.0f}s" if secs >= 1 else "Thought briefly"

    # --- actions ----------------------------------------------------------------------------

    def interrupt(self) -> None:
        if self.approval is not None:   # Esc answers the question first
            self.approval.answer("no")
            return
        if self.running:
            self.agent.interrupt()
            self.notify("Stopping…")

    def action_toggle_think(self) -> None:
        self.show_reasoning = not self.show_reasoning
        for box in self.query(".reasoning").results(Collapsible):
            box.collapsed = not self.show_reasoning
        self.notify(f"reasoning {'shown' if self.show_reasoning else 'hidden'}")

    def action_toggle_agents(self) -> None:
        self.query_one(".agents").toggle_class("shown")


def _model_options(current: Ref) -> list[tuple[str, str]]:
    """The picker's entries: the model's short name, with its provider when not OpenRouter."""
    out = []
    for m in choices(current):
        provider, _, model = m.partition(":")
        name = model.split("/")[-1]
        out.append((f"{name}" if provider == "openrouter" else f"{name} · {provider}", m))
    return out


def pane_of(widget: object) -> SessionPane | None:
    """The session a widget belongs to (the focused input's, usually)."""
    node = widget
    while node is not None and not isinstance(node, SessionPane):
        node = getattr(node, "parent", None)
    return node


# --- the one-session app ------------------------------------------------------------------------

class DiwanApp(ThemedApp):
    TITLE = "diwan"
    CSS = """
    Screen { layout: vertical; }
    """
    BINDINGS: ClassVar = [
        Binding("escape", "interrupt", "Stop", priority=True),
        Binding("ctrl+c", "interrupt_or_hint", "Stop", priority=True, show=False),
        Binding("ctrl+t", "toggle_think", "Reasoning"),
        Binding("ctrl+q", "quit", "Quit"),
        *ThemedApp.THEME_BINDINGS,
    ]

    def __init__(self, make_agent: Callable[[Log, Ref], Agent], log: Log, cwd: Path,
                 router: Router, ref: Ref, *, approvals: Approvals | None = None,
                 show_reasoning: bool = False, first_prompt: str | None = None):
        super().__init__()
        self.setup_themes()
        self.pane = SessionPane(make_agent, log, cwd, router, ref, approvals=approvals,
                                show_reasoning=show_reasoning, first_prompt=first_prompt,
                                prompt_id="prompt")

    # the session, as the tests and commands see it
    @property
    def agent(self) -> Agent:
        return self.pane.agent

    @property
    def session(self) -> Session:
        return self.pane.session

    @property
    def session_log(self) -> Log:
        return self.pane.session_log

    @property
    def running(self) -> bool:
        return self.pane.running

    @property
    def prompt(self) -> Prompt:
        return self.pane.prompt

    @property
    def chat(self) -> VerticalScroll:
        return self.pane.chat

    @property
    def ref(self) -> Ref:
        return self.pane.ref

    def command(self, text: str) -> None:
        self.pane.command(text)

    def submit(self, text: str) -> None:
        self.pane.submit(text)

    def compose(self) -> ComposeResult:
        yield self.pane

    @on(SessionPane.Closed)
    def _session_closed(self) -> None:
        self.exit()

    def action_interrupt(self) -> None:
        if isinstance(self.screen, ModalScreen):
            self.screen.dismiss("no")
            return
        self.pane.interrupt()

    def action_interrupt_or_hint(self) -> None:
        if self.pane.running:
            self.action_interrupt()
        else:
            self.notify("Ctrl+Q quits.")

    def action_toggle_think(self) -> None:
        self.pane.action_toggle_think()


def _settle(answer: Future[str], value: str) -> None:
    if not answer.done():
        answer.set_result(value)
