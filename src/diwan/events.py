"""What the loop tells the UI: its state, tool calls, retries, the context gauge, turn ends,
and the model's own stream events passed through."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from tarjuman import Event, Limits, TarjumanError, ToolCall, ToolResult, Usage

from .context import ContextUse

State = Literal["thinking", "running", "waiting", "idle"]
Reason = Literal["done", "max_tokens", "max_steps", "interrupted", "error"]


@dataclass
class StateChanged:
    state: State


@dataclass
class ToolStarted:
    call: ToolCall


@dataclass
class ToolFinished:
    call: ToolCall
    result: ToolResult


@dataclass
class Retrying:
    error: TarjumanError
    attempt: int
    wait: float


@dataclass
class ContextChanged:
    context: ContextUse


@dataclass
class ContextCleared:
    """Old tool outputs were cleared to save context (the log keeps them)."""
    text: str


@dataclass
class ContextSummarized:
    """The oldest messages were summarized (the log keeps them), or a summary failed."""
    text: str


@dataclass
class UserAdded:
    """A message the user typed while the agent worked, now given to the model."""
    text: str


@dataclass
class ChildEvent:
    """Something a child agent (the `agent` tool) did: its state, tools, summaries, its end."""
    id: str        # the child's session id
    task: str
    event: StateChanged | ToolStarted | ToolFinished | ContextSummarized | TurnEnded


@dataclass
class TurnEnded:
    reason: Reason
    steps: int
    usage: Usage
    error: str | None = None
    plan: Limits | None = None   # a subscription's windows, when the provider reported them


UIEvent = (StateChanged | ToolStarted | ToolFinished | Retrying | UserAdded | ChildEvent
           | TurnEnded | ContextChanged | ContextCleared | ContextSummarized | Event)
