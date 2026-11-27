# Plan: use the Claude subscription from Diwan

Status: **plan, revised after peer review.** Nothing implemented. Written 2026-11-26
against diwan `5f362a7` and tarjuman `2dc0ec6`. The response to the review is in
[claude-subscription-plan-response.md](claude-subscription-plan-response.md).

## 1. Goal

When Claude Code has credentials on the machine, Diwan can run Claude models on the
user's subscription with those credentials: no separate sign-in, no OAuth flow inside
Diwan, no billing through Tarjuman's API-key path.

Concretely:

- `diwan --provider claude-code -m claude-opus-5-5` works.
- Diwan maintains a hard-coded list of subscription models for the picker, starting
  with the latest releases across Claude families. Maintain plan availability with
  that list, including temporary access when a release opens to another tier.
- Model IDs remain selectable through `-m`.
- Switching to and from them with `/model` works like any other provider.

## 2. Constraints (the owner's call, not up for redesign)

1. **No OAuth flow in Diwan.** Diwan never asks anyone to sign in; it only uses
   credentials that already exist on disk.
2. **No token refresh.** Diwan never calls `/v1/oauth/token` and never writes to the
   credentials file. If the access token is expired, Diwan says so and stops.
   (Rationale: every refresh rotates the refresh token and kills the previous one;
   refreshing behind Claude Code's back would break the user's Claude Code.)
3. **The credential folder is chosen by an env var**, because one machine can hold
   several accounts and the default folder is not necessarily the wanted one.
4. Read-only with respect to everything under the Claude config folder.
5. **No endpoint override for this provider.** A subscription token is bound to one
   host; a stray `--base-url` or `DIWAN_BASE_URL` must not be able to send it
   elsewhere.

Out of scope, deliberately: `claude setup-token` / `CLAUDE_CODE_OAUTH_TOKEN`,
credential refresh, any UI for account selection beyond the env var.

## 3. Background: what a subscription token requires

Evidence: a private reference implementation on the development machine (paths
deliberately omitted from this public document) and a private notes file. What matters
here are the wire facts and where the values come from; the rest is not needed to
review the plan, and the values can be re-captured from the installed CLI at any time
(§9.2).

A subscription (Pro/Max) OAuth token is only accepted on requests shaped like the
first-party Claude Code CLI. Two parts, both required:

**(a) Headers.** Bearer auth, no `x-api-key`, plus (measured, not inferred — the full
reference and the re-capture procedure are in
[claude-code-wire.md](claude-code-wire.md)):

| Header | Value |
|---|---|
| `authorization` | `Bearer <access_token>` |
| `anthropic-beta` | core, always: `claude-code-20250219,oauth-2025-04-20,interleaved-thinking-2025-05-14,context-management-2025-06-27`; the client adds feature flags per request (see the wire doc §4). Replaces any other beta value. |
| `user-agent` | `claude-cli/2.1.332 (external, cli)` |
| `x-app` | `cli` |
| `anthropic-dangerous-direct-browser-access` | `true` |
| `x-claude-code-session-id` | one uuid per session, stable across turns |
| `x-stainless-arch` / `-lang` / `-os` | `x64` / `js` / `Linux` |
| `x-stainless-runtime` / `-runtime-version` | `node` / `v26.12.1` |
| `x-stainless-package-version` | `0.128.0` |
| `x-stainless-retry-count` / `-timeout` | `0` / `600` |

Two corrections from the capture of 2026-11-26, both of which the earlier draft had wrong:

- `x-client-request-id` and `x-anthropic-billing-header` are **not** sent by the real
  client. Only `x-claude-code-session-id` is. The version of this plan before the capture
  carried those two from a third-party proxy's recipe; the plan now sends only the
  session id.
- The client's beta string is a core plus per-request feature flags, not one fixed list.
  Diwan sends the core plus the flags it actually uses
  (`mid-conversation-tool-changes-2026-07-01` for deferred tools,
  `extended-cache-ttl-2025-04-11` for the 1h cache TTL).

**(b) System prompt.** Every request carries the identity line as the first system block:

```
You are Claude Code, Anthropic's official CLI for Claude.
```

It is a **prefix**, not the client's prompt: the CLI also sends side requests with a
totally different system prompt, and the line is still block 0 there (wire doc §3). So
Diwan keeps its own prompt verbatim as block 1 and sends this line as a separate block 0.

Measured on 2026-11-26: folding the line into Diwan's prompt (one block) is refused with
`429 rate_limit_error: Error`; as its own block it is accepted. The line is required — a
request with no system block gets the same 429.

### 3.1 Consequences for Diwan's request shape

- Tarjuman builds its headers from scratch (`provider.py:63, 80-82`), but httpx still adds
  its client defaults on the wire: `accept: */*`, `accept-encoding`, `connection`. The row
  overrides `user-agent` and `accept`; the other two are identical on every Tarjuman call
  today and are left alone.
- `_assistant_part` (`anthropic.py:210-223`) already degrades unsigned thinking to
  plain text and drops redacted blocks without a replay entry, which satisfies the
  "no unsigned thinking on this path" rule by construction.
- Deferred tools (`defer_loading`) add `mid-conversation-tool-changes-2026-07-01` to the
  beta (`anthropic.py:173-177`). The capture shows the real client **sends that beta on
  every agent turn**, so it is accepted on this path. The plan still sets
  `tool_changes: false` for the first version (deferred tools fall back to
  `visible_tools`, the existing gateway fallback) so the initial live test varies one
  thing at a time; turning it on is a one-line row change, and open question §11-5.

### 3.2 How the credential file looks

`<config>/.credentials.json`, mode 600. Only one key is ours:

```json
{"claudeAiOauth": {"accessToken": "...", "refreshToken": "...",
                   "expiresAt": 1795000000000, "subscriptionType": "pro",
                   "loginEnded": "..."}}
```

`expiresAt` is epoch **milliseconds**. `loginEnded` appears on a dead login.
`mcpOAuth` and any other keys belong to Claude Code; Diwan reads none of them.

### 3.3 Why the folder is selectable

A machine can hold several Claude Code profiles, and the default one (`~/.claude`) is
not necessarily the account the user wants or even a live login. Account specifics are
deliberately omitted from this public document. The behavior is: use the folder named
by the env var; if that folder's login is unusable, refuse with a message naming the
state and the folder — never fall back to another account.

## 4. Design

A new provider row, `claude-code`, speaking Anthropic Messages against
`https://api.anthropic.com/v1/messages?beta=true`, with:

- `auth: "bearer"` — a token callable instead of an API key,
- all static cloaking headers in the row's existing `"headers"` dict,
- `tool_changes: false`,
- `catalog: "anthropic"` (the catalog already has the 16 Claude model ids),
- `key_env: ""` and `key_optional: true` (no key env; see §5.1 on why the shared
  factory is not edited).

The credential module in Diwan resolves the config folder, reads
`claudeAiOauth.accessToken`, and returns it. The identity line goes into Diwan's
system prompt for this provider only.

Why a table row rather than constructing `Anthropic(...)` directly in Diwan: the
table already drives `--provider` choices (`cli.py:132`), `parse()` for
`provider:model` refs (`models.py:44-47`),
`describe()`/`/models` (catalog lookup), and session resume. A direct construction
would need a parallel name registry in all of those.

Why no "connection" abstraction on top of the provider: see the response document,
dispute A. One provider, one connection, chosen by env var.

## 5. Changes

### 5.1 Tarjuman

**`src/tarjuman/provider.py` — `HTTPProvider.__init__` (line 55) and `_events` (line 128).**

Add an instance-level endpoint so a provider can carry a query string without
shadowing the `ClassVar` contract:

```python
def __init__(self, ..., path: str | None = None, ...):
    ...
    self.endpoint = path or type(self).path     # `path` ClassVar stays the default
```

`_events` uses `self.base_url + self.endpoint`. `models_path` and
`served_windows` are untouched.

**`src/tarjuman/anthropic.py` — `Anthropic.__init__` (line 66) and `headers()` (line 173).**

```python
def __init__(self, api_key: str | None, *, base_url: str = "https://api.anthropic.com",
             provider: str = "anthropic", headers: dict[str, str] | None = None,
             auth: str = "api-key", token: Callable[[], str] | None = None,
             path: str | None = None, session_header: str | None = None, ...):
    if auth not in ("api-key", "bearer"):
        raise ValueError(f"unknown auth mode {auth!r}")
    if auth == "bearer" and token is None:
        raise ValueError("auth='bearer' needs a token callable")
    if auth == "api-key" and token is not None:
        raise ValueError("a token callable only makes sense with auth='bearer'")
    h = {"anthropic-version": API_VERSION, **(headers or {})}
    if auth == "api-key" and api_key:
        h["x-api-key"] = api_key
    self._token = token if auth == "bearer" else None
    self._session = (session_header, str(uuid4())) if session_header else None
    super().__init__(base_url, provider, h, path=path, ...)
```

`headers()` becomes:

```python
def headers(self, body):
    base = self._headers
    if self._token:
        base = {**base, "authorization": f"Bearer {self._token()}"}
    if self._session:
        name, value = self._session
        base = {**base, name: value}
    if not any(t.get("defer_loading") for t in body.get("tools") or []):
        return base
    beta = ",".join(b for b in (base.get("anthropic-beta"), TOOL_CHANGES_BETA) if b)
    return {**base, "anthropic-beta": beta}
```

Notes:
- `token()` is called per request. It re-reads the credential file (see §5.2), so a
  token renewed by Claude Code in another terminal is picked up without a restart.
  This is re-reading, not refreshing.
- Valid combinations are exactly `("api-key", key)` and `("bearer", token)`; the
  contradictory ones raise at construction, locally.
- `context_window()` → `tokens.served_windows()` sends `self._headers` without auth,
  gets a 401 and returns `{}` (`tokens.py:26-34` swallows it). Harmless: the catalog
  knows every Claude model. Not changed.

**`src/tarjuman/providers.py` — allowlist only, no other edit.**

- line 17-18: add `"auth"`, `"path"`, `"session_header"` and **`"tool_changes"`** to `_QUIRKS`.
  `tool_changes` is **missing today**; without it a row's `tool_changes: false` is
  silently dropped, `Anthropic` falls back to `None`, and `target()` switches
  deferred tools on for the `claude-opus-5`/`fable-5` prefixes on the official host —
  which appends `mid-conversation-tool-changes` and breaks the beta string. This is
  the one required change to the allowlist, and it needs a test through the public
  factory (§7).
- line 31 is **not modified**. The new row carries `"key_env": ""`; the existing
  expression yields `None`, and `key_optional: true` lets it through.

**`src/tarjuman/data/providers.json`.** New row:

```json
"claude-code": {
  "protocol": "anthropic-messages",
  "base_url": "https://api.anthropic.com",
  "path": "/v1/messages?beta=true",
  "auth": "bearer",
  "key_env": "",
  "key_optional": true,
  "catalog": "anthropic",
  "tool_changes": false,
  "session_header": "x-claude-code-session-id",
  "stall": 120,
  "headers": {
    "accept": "application/json",
    "user-agent": "claude-cli/2.1.332 (external, cli)",
    "x-app": "cli",
    "anthropic-dangerous-direct-browser-access": "true",
    "anthropic-beta": "claude-code-20250219,oauth-2025-04-20,interleaved-thinking-2025-05-14,context-management-2025-06-27",
    "x-stainless-arch": "x64",
    "x-stainless-lang": "js",
    "x-stainless-os": "Linux",
    "x-stainless-package-version": "0.128.0",
    "x-stainless-retry-count": "0",
    "x-stainless-runtime": "node",
    "x-stainless-runtime-version": "v26.12.1",
    "x-stainless-timeout": "600"
  },
  "_sources": {
    "headers": "captured from a live Claude Code client; re-capture when Anthropic bumps the gate",
    "path": "real Claude Code appends ?beta=true for OAuth accounts"
  }
}
```

### 5.2 Diwan

**`src/diwan/claude.py` (new, ~40 lines).** Read-only. No network in v1.

```python
PROVIDER = "claude-code"
IDENTITY = "You are Claude Code, Anthropic's official CLI for Claude."

def config_dir() -> Path:
    """DIWAN_CLAUDE_CONFIG_DIR, else CLAUDE_CONFIG_DIR, else ~/.claude.

    The Diwan-specific name comes first on purpose: setting CLAUDE_CONFIG_DIR in
    ~/.diwan/env would put it in os.environ, and every `claude` Diwan's bash tool
    launches would inherit it, silently changing the CLI's account too."""

def credentials() -> dict:        # raises TarjumanError with a readable message
def token() -> str:               # credentials()["claudeAiOauth"]["accessToken"]
def problem() -> str | None:      # None when usable, else one sentence
```

`problem()` cases:

| situation | message |
|---|---|
| no file | `no Claude Code credentials at <path>; set DIWAN_CLAUDE_CONFIG_DIR to another account` |
| `loginEnded` present | `the login in <path> has ended; sign in again with claude, or point DIWAN_CLAUDE_CONFIG_DIR at another account` |
| `expiresAt` in the past | `the Claude Code access token in <path> expired at <time>; run claude once to renew it` |
| no `claudeAiOauth` | same as "no file", naming the path |

No refresh, no write. Errors surface as `TarjumanError(INVALID_CREDENTIAL, ...)`, which
`cli.py:197-199` already prints in red before the UI starts.

**`src/diwan/models.py`.**

- `DEFAULT_MODELS` (line 19-20): `"claude-code": "claude-sonnet-5-5"`.
- `Router.client` (line 52-55):
  ```python
  if name == claude.PROVIDER:
      if url:                     # --base-url / DIWAN_BASE_URL: never for this token
          raise TarjumanError(errors.INVALID_REQUEST,
                              "--base-url cannot be used with the claude-code provider")
      why = claude.problem()
      if why: raise TarjumanError(errors.INVALID_CREDENTIAL, why)
      self._clients[name] = providers.connect(name, app=APP, token=claude.token)
  ```
- Keep the subscription picker list in `src/diwan/models.py`. With a usable profile,
  `choices()` includes the maintained entries offered for its plan. Update this list
  as releases and tier availability change. Hide subscription entries when the
  profile is unusable. `switch()` calls
  `router.client()`, which re-validates even for a cached client, so a stale cached
  connection cannot be switched back to and logged before the next request fails.

**`src/diwan/prompt.py` — `system_prompt()` (line 72).**

```python
text = BASE.format(...)
if provider == claude.PROVIDER:
    text = f"{claude.IDENTITY}\n\n{text}"
```

The function already receives the provider name, and `Agent.__init__` rebuilds the
prompt on `/model` (`agent.py:70-73`), so switching away drops the line automatically.

**`src/diwan/paths.py` and `src/diwan/sandbox.py` — the credential file is a secret.**

`~/.claude` is not in `SECRET_PLACES` (`paths.py:17-19`), so the file is outside the
project and only requires approval; the sandbox runs with network on by default. Add
the **file**, not the folder, to `PathPolicy`'s secrets (and therefore to the
sandbox's hidden set): `<config_dir>/.credentials.json` for both the default and the
resolved env-var location. Folder-level protection is wrong here — blanking `~/.claude`
would break a `claude` launched from Diwan's bash tool. `PathPolicy.secret()` matches
`real == s`, so a file entry works, and `resolve()` follows symlinks, so a symlinked
custom folder is covered.

**`src/diwan/tui.py`, `src/diwan/ui.py`, `src/diwan/present.py`, `src/diwan/commands.py`
— usage instead of cost.** Built. Anthropic reports a subscription's five-hour and
seven-day windows on every response (`anthropic-ratelimit-unified-*`), so Tarjuman parses
them into `Limits` and keeps the last values on the client (`provider.limits`). Diwan
shows `plan 5h 0% · 7d 13%` in both footers (yellow at 80%, red at 95%) and `/usage`
lists each window with its reset time and status; `/cost` stays as an alias. Providers
that report no windows keep showing the cost as before.

### 5.3 What does not move

- `--provider` choices: automatic (`cli.py:132` reads `providers.names()`).
- `-m claude-code:claude-opus-5-5`: automatic (`models.parse`).
- `/models claude-code`: automatic (`listing()` reads the table's catalog).
- Rooms and ACP: they go through `Router.client`.
- Subagents: they inherit the parent's client directly (`agent.py`), so there is no
  router branch to add — the earlier claim that they go through `Router.client` was
  wrong.
- `Log` records `provider`/`model`, so resume works if credentials are still present.
  If they are not, `router.client` raises before the turn starts: an explicit error,
  never a silent account or billing switch.

## 6. Configuration

One line in `~/.diwan/env` (already chmod 600, loaded at `cli.py:127`):

```
DIWAN_CLAUDE_CONFIG_DIR=<path to the wanted Claude Code profile>
```

Without it, Diwan reads `~/.claude`; if that login is dead, it refuses with the
message above. No magic account fallback.

## 7. Tests

Tarjuman (`tests/test_subscription.py`):
- `auth="bearer"` sends `authorization` and no `x-api-key`; `auth="api-key"` unchanged.
- Contradictory auth/credential combinations raise at construction.
- Row headers arrive verbatim; the beta equals the row's string exactly and is not
  merged with `TOOL_CHANGES_BETA` while `tool_changes` is false.
- **Factory test (the regression the review asked for):** `providers.connect` on an
  existing API-key provider with and without its env var, plus a `claude-code` row
  asserting `tool_changes=False` survives the factory and `auth` reaches the client.
- `path` produces the `?beta=true` URL through `endpoint`.
- The session header is present on every request and its value is stable for one client.
- The token callable is called once per request (a counter).

Diwan (`tests/test_claude.py`):
- Fixture credential files under `tmp_path`: valid, `loginEnded`, expired, missing,
  no `claudeAiOauth`.
- `config_dir()` precedence: `DIWAN_CLAUDE_CONFIG_DIR` > `CLAUDE_CONFIG_DIR` > `~/.claude`.
- `problem()` message for each case.
- `Router.client("claude-code")` refuses with `--base-url` set, refuses when
  unusable, returns a client when usable.
- Exercise the picker with an empty user model file. Cover a usable profile, an
  unusable one, and a fixture in which a model temporarily opens to another tier.
  Changing the availability entry should be sufficient for the picker to reflect it.
- `switch()` back to an unavailable cached connection raises and leaves the agent
  unchanged — no `model_switch` event recorded.
- File tools and sandboxed bash cannot read the credentials file, including through a
  symlinked custom folder.
- `system_prompt(..., provider="claude-code")` opens with the identity line once;
  another provider does not contain it.

No test may read the real `~/.claude`.

## 8. Manual verification (the only thing that proves it)

1. `diwan --provider claude-code -m claude-sonnet-5-5 -p "reply with ok"`.
2. A tool-using task (read a file, grep) to confirm tools and streaming.
3. `/model` from `claude-code:…` to `openrouter:…` and back, mid-session.
4. One long-enough step to see a cache read in the usage line.
5. With an unusable folder selected: expect the refusal message, not a stack trace.
6. Resume a `claude-code` session with the folder removed: expect a clean error
   before the turn, and the old log untouched.

If any request 429s, see §9 risk 1.

## 9. Risks and unknowns

1. **What the API actually gates on is still unmeasured.** The request shape is now
   captured exactly (wire doc), but no capture shows *which* part of it the server checks.
   The identity line, the beta core and the stainless block are all present in the real
   client; a live request that omits one is the only way to know if it was required. The
   §10 probe does that.
2. **Pinned constants.** `user-agent` and the stainless block encode a Claude Code
   release. They live in the row, so re-pinning is a JSON edit and one live request,
   not a code change.
3. **The identity line changes model behaviour**, not just the gate: the model will
   believe it is Claude Code. Unavoidable — no alternative string is accepted.
4. **Expired mid-session.** If the token lapses during a long session and Claude Code
   is not running, requests fail with `INVALID_CREDENTIAL` and the session must be
   resumed after renewal. Accepted, by constraint 2.
5. **Rate limits** on a subscription differ from API-key limits; a long Diwan loop may
   hit them. Not designed around.

## 10. The probe that settles the gate (optional, ~1 cent)

The captured shape is the safe maximum. Three live requests, `max_tokens: 8`, shrink it:

(a) everything captured, Diwan's own prompt, **no identity block**;
(b) as (a) plus the identity block (i.e. the shape v1 ships);
(c) as (b) with `metadata.user_id` added.

If (a) is accepted, the identity line is not required and Diwan runs with its own prompt
only, which is the owner's preference. If only (b) works, v1 is right as written. If (c) is
what unlocks rate limits or attribution, the metadata field becomes part of the row.

## 11. Open questions for the reviewer

1. **`?beta=true`** — the real client always appends it (wire doc §2), so v1 does too. Is
   it required, or does the plain endpoint accept Bearer? Only the §10 probe answers it.
2. **Identity in the prompt vs. the library.** The capture proves it is a prefix added
   per request, so it can live in Diwan's prompt builder and be dropped for any other
   provider. The alternative — a generic `system_prefix` row field honored in
   `Anthropic.body()` — is cleaner conceptually but adds library surface for one caller.
3. **Cost provenance.** Resolved for subscriptions: a plan has usage, not prices, and the
   windows are reported by the API, so the footer and `/usage` show them and no dollar
   figure. Still open for API-key providers: Tarjuman fills a missing cost from the
   catalog, so an Anthropic API session shows an estimate as if it were a charge. The
   review's earlier proposal (a `reported` vs `estimated` source on `Usage`) is the way
   to close that, and it no longer needs to touch the subscription path.
4. **Naming.** `claude-code` as the provider id (refs read
   `claude-code:claude-sonnet-5-5`). It also lands in session logs, and replay keys on
   `(provider, protocol, model)`, so a session alternating with `anthropic:` will not
   replay reasoning blocks across the two — the same degradation as any cross-provider
   switch. Alternative ids: `claude`, `subscription`.
5. **Deferred tools from the start?** The capture shows the OAuth path accepts
   `mid-conversation-tool-changes-2026-07-01`. v1 keeps `tool_changes: false` only to
   vary one thing at a time; enabling it later is a one-line row change. If the response
   to the review prefers fewer moving parts, it can be on from day one.

## 12. Rejected alternatives

- **Full OAuth + refresh**: needs write-back into Claude Code's credential file, with
  rotation races. Rejected by the owner.
- **`claude setup-token` / `CLAUDE_CODE_OAUTH_TOKEN`**: official and refresh-free, but
  a separate manual step the owner does not want. Possible later addition.
- **A subclass of `Anthropic` living in Diwan**: zero library changes, but requires a
  parallel provider-name registry for `--provider`, `-m`, the picker and `describe()`.
- **A "connection" layer above the provider** (review suggestion): one caller today;
  see the response document, dispute A.
- **An MCP-style local proxy process**: a second moving part for no benefit.
- **Enabling deferred tools here**: the beta string would need
  `mid-conversation-tool-changes-2026-07-01` appended, unproven on this path. Revisit
  after §8 passes.
