"""Which model answers, and through which provider.

A model is named `provider:model` (`anthropic:claude-sonnet-5-5`,
`openrouter:deepseek/deepseek-v4-flash`); a bare id stays on the current provider, so
OpenRouter ids that contain a colon (`...:free`) still work. One client per provider is
created on first use and kept for the session."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from tarjuman import App, Provider, TarjumanError, catalog, errors, providers

from . import claude
from .agent import Agent
from .present import fmt_window

# the model used when none is given, per provider ("local" has none: say which with -m)
DEFAULT_MODELS = {"openrouter": "deepseek/deepseek-v4-flash", "anthropic": "claude-sonnet-5-5",
                  "deepseek": "deepseek-v4-flash", "openai": "gpt-5",
                  claude.PROVIDER: "claude-sonnet-5-5"}

# how providers that show the calling app (OpenRouter) name Diwan
APP = App("Diwan", "https://github.com/Zine-Elabidine/diwan")


@dataclass(frozen=True)
class Ref:
    provider: str
    model: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


def parse(text: str, default_provider: str) -> Ref:
    head, sep, tail = text.strip().partition(":")
    if sep and tail and head in providers.names():
        return Ref(head, tail)
    return Ref(default_provider, text.strip())


class Router:
    def __init__(self, default_provider: str, base_url: str | None = None):
        """`base_url` points the default provider elsewhere (a local server, a gateway)."""
        self.default = default_provider
        self.base_url = base_url
        self._clients: dict[str, Provider] = {}

    def client(self, name: str) -> Provider:
        """Raises TarjumanError if the provider is unknown, its key is missing, or a
        subscription credential is unusable. The check runs even for a cached client, so a
        switch back to a connection that stopped working fails before it is recorded."""
        if name == claude.PROVIDER:
            self._check_subscription()
        if name not in self._clients:
            if name == claude.PROVIDER:
                self._clients[name] = providers.connect(name, app=APP, token=claude.token)
            else:
                url = self.base_url if name == self.default else None
                self._clients[name] = providers.connect(name, base_url=url, app=APP)
        return self._clients[name]

    def _check_subscription(self) -> None:
        if self.base_url:
            raise TarjumanError(
                errors.INVALID_REQUEST,
                "--base-url cannot be used with the claude-code provider: its token is bound "
                "to Anthropic's API")
        why = claude.problem()
        if why:
            raise TarjumanError(errors.INVALID_CREDENTIAL, why)

    def ref(self, text: str) -> Ref:
        return parse(text, self.default)


def describe(ref: Ref) -> str:
    """One line about a model from the catalog: context, output limit, price."""
    client_catalog = (catalog.providers_table().get(ref.provider) or {}).get("catalog")
    info = catalog.lookup(client_catalog, ref.model) if client_catalog else None
    if info is None:
        return f"{ref}  (not in the catalog)"
    parts = [str(ref)]
    if info.context:
        parts.append(f"{fmt_window(info.context)} context")
    if info.reasoning:
        parts.append(f"reasoning: {', '.join(info.levels)}" if info.levels else "reasoning")
    if info.price:
        parts.append(f"${info.price.input:g} in / ${info.price.output:g} out per M")
    if info.status:
        parts.append(info.status)
    return " · ".join(parts)


def switch(agent: Agent, router: Router, text: str) -> Ref:
    """Move the running conversation to another model. Raises TarjumanError (unknown
    provider, missing key) and leaves the agent unchanged in that case."""
    ref = router.ref(text)
    client = router.client(ref.provider)
    agent.use(client, ref.model)
    return ref


def listing(query: str, default_provider: str, limit: int = 20) -> list[str]:
    """`/models [provider] [text]`: catalog models matching the text, cheapest first."""
    words = query.split()
    provider = words.pop(0) if words and words[0] in providers.names() else default_provider
    needle = " ".join(words).lower()
    cat = (catalog.providers_table().get(provider) or {}).get("catalog")
    if not cat:
        return [f"{provider} has no catalog: any model id its server accepts will work"]
    found = []
    for model_id in catalog.models(cat):
        info = catalog.lookup(cat, model_id)
        if needle in model_id.lower() and info and info.tools and info.status != "deprecated":
            found.append(((info.price.input if info.price else 1e9), describe(Ref(provider, model_id))))
    found.sort()
    lines = [line for _, line in found[:limit]]
    if len(found) > limit:
        lines.append(f"... {len(found) - limit} more; add words to narrow it")
    return lines or [f"no {provider} model matches {needle!r}"]


# the subscription models the picker offers. Ids only: limits, prices and reasoning come
# from the catalog. Deliberately short — which models a plan includes is not something this
# machine can verify, and a model the plan lacks comes back as a plain error.
SUBSCRIPTION_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5")


def choices(current: Ref) -> list[str]:
    """The models a picker offers: the current one, those listed in ~/.diwan/models (one
    `provider:model` per line), the subscription models while that credential is usable,
    then each provider's default. Subscription entries are left out while it is not, so the
    picker never offers a dead connection."""
    path = Path(os.environ.get("DIWAN_HOME", Path.home() / ".diwan")) / "models"
    try:
        listed = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                  if line.strip() and not line.startswith("#")]
    except OSError:
        listed = []
    usable = claude.problem() is None
    found = [str(current), *listed, *(f"{p}:{m}" for p, m in DEFAULT_MODELS.items())]
    if usable:
        found += [f"{claude.PROVIDER}:{m}" for m in SUBSCRIPTION_MODELS]
    found = list(dict.fromkeys(found))   # in order, once each
    if not usable:
        prefix = claude.PROVIDER + ":"
        found = [m for m in found if not m.startswith(prefix)]
    return found
