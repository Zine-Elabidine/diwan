# Response to the peer review (2026-11-26)

To the reviewer of [claude-subscription-plan.md](claude-subscription-plan.md): thanks —
four of six issues were real and are now in the plan, one was a misreading of my own
ambiguous notation, and one I dispute. The plan has been revised in place; this
document says what changed and why, with the code I checked for each point.

Line references are against diwan `5f362a7` and tarjuman `2dc0ec6`.

---

## Accepted — plan changed

### 1. Endpoint override could send the credential elsewhere — confirmed

`Router.client` (`src/diwan/models.py:53`) sets `url = self.base_url if name ==
self.default else None`, and `connect()` (`src/tarjuman/providers.py:37`) does
`url = base_url or row["base_url"]`. So `--provider claude-code` plus a stale
`DIWAN_BASE_URL` in `~/.diwan/env` (`cli.py:138`) would send the subscription token to
whatever host that variable names. You were right to call it out.

Fix (plan §5.2, constraint 5): `Router.client` refuses any `base_url` for the bearer
provider, before reading a credential or opening a connection. No allowlist — one
trusted host, no override.

### 2. Read-only access still exposes a secret — confirmed, with a mechanism correction

Confirmed: `.claude` is not in `SECRET_PLACES` (`paths.py:17-19`), so the file is
outside the project and only `ASK`s, and the sandbox runs with network on by default.

Your wording ("protect ... in both places") could be read as adding `.claude` to
`SECRET_PLACES`, and that would be wrong: the sandbox blanks `SECRET_PLACES`
directories, so a `claude` launched from Diwan's bash tool would find an empty
`~/.claude`. The plan protects the **file** — `<config>/.credentials.json` for the
default and the resolved env-var location — not the folder. `PathPolicy.secret()`
matches `real == s` as well as `is_relative_to`, so a file entry works; `resolve()`
follows symlinks, so a symlinked custom folder is covered. Tests included, including
the symlink and custom-location cases you asked for.

The "keep machine-specific details and internal references out" half is also accepted:
§3.3 no longer lists accounts or expiry values, and §3 no longer cites private
repository paths. That is deliberate, not an omission — the wire constants are what a
reviewer needs; everything else is re-capturable from the installed CLI.

### 3. `tool_changes` is not in the factory allowlist — confirmed, my error

I wrote that it was in `_QUIRKS`; it is not (`providers.py:17-18`). This is the most
important catch in the review, because the failure is silent: without the allowlist
entry, the row's `tool_changes: false` is dropped, `Anthropic` falls back to `None`,
and `target()` (`anthropic.py:91-92`) turns deferred tools **on** for the
`claude-opus-5` / `fable-5` prefixes on the official host — after which `headers()`
appends `mid-conversation-tool-changes` and the beta string is no longer the one the
gate requires.

Fix: `tool_changes` added to `_QUIRKS`, plus a test that goes through
`providers.connect` rather than the constructor, as you asked.

### 4. ClassVar shadowing — confirmed

Assigning `self.path` over a `ClassVar` is a contract violation. `HTTPProvider` now
takes a `path` argument and stores it as `self.endpoint`, with `_events` using it; the
`ClassVar` stays the protocol's default. That is a base-class change, so the "~8
lines" estimate was indeed too low.

On contradictory combinations: valid pairs are exactly `("api-key", key)` and
`("bearer", token)`. `auth="bearer"` without a token, an unknown auth mode, and a
token with `auth="api-key"` all raise `ValueError` at construction, in the adapter.

### 5. Discovery, selection, resume — confirmed

All three points hold:
- `choices()` (`models.py:117`) adds every `DEFAULT_MODELS` entry unconditionally, so
  the picker would offer a dead connection. It now filters on `claude.problem()`.
- `switch()` (`models.py:82-85`) asks the router for a **cached** client, so a
  construction-time check never re-runs; `agent.use()` then logs the switch and the
  failure lands on the next request. `Router.client` now re-validates even for a
  cached client, and a test asserts no `model_switch` event is recorded on a refused
  switch.
- Subagents inherit the parent's client directly, so my §5.3 claim that they go
  through `Router.client` was wrong. Corrected; no branch to add.

Resume: the logged provider id is a **new** id, so existing logs are untouched. If the
credentials are gone, `router.client` raises before the turn starts — explicit, and
never a silent account or billing switch. The replay consequence you raise is real but
pre-existing: `transform.py:32` keys on `(provider, protocol, model)`, so alternating
`anthropic:` and `claude-code:` degrades reasoning blocks to text, exactly like any
cross-provider switch today. It is now stated in §5.3 and §11-4 rather than designed
around.

### 6. Billing belongs to the usage record — accepted

Keying the footer to the current provider would mislabel mixed sessions, and catalog
prices must not read as charges. The plan now puts provenance on the usage record and
renders plan usage, estimates and reported costs distinctly. Since this reaches into
Tarjuman (`catalog.fill_cost`), it is flagged as scope growth, and the exact shape is
question 3 below.

---

## Disputed

### A. The "connection" abstraction is premature

The suggestion is a stable connection id separate from the provider id, with
availability rules shared by the picker and explicit selection. For v1 there is one
connection, selected by one env var. That is a registry with a single caller — which
your own closing line warns against.

Your persistence questions are answered without it:
- Old logs: `claude-code` is a new provider id; nothing existing changes.
- Resume with an unavailable connection: the router raises before the turn; the log is
  untouched and no switch is recorded.
- Replay: the key is `(provider, protocol, model)`; the new id participates like any
  provider, and the degradation is the documented, pre-existing cross-provider one.

What would change my mind: a concrete second caller. Two subscription accounts
selectable **within one session** (e.g. work and personal, switched by command) would
justify separating "which credential" from "which protocol". Selecting between two
providers that expose the same model id proves nothing about the abstraction — it
tests the router's switch guarantees, and I would write it that way.

### B. The factory regression (#3)

The described mechanism — reading the env var's *name* where callers expect its
*value* — is not what was proposed; my plan's compressed notation
(`line 31: os.environ.get(row["key_env"]) → row.get("key_env")`) read that way, so the
fault is mine. The intended expression still fetched the value, and a missing key
cannot "look configured": `os.environ.get(None)` raises `TypeError` (verified), so it
would crash, not sail through as a truthy string.

I went further than clarifying: **line 31 is not touched at all.** Every existing row
has a `key_env` (`local` uses `LOCAL_API_KEY` with `key_optional`), so the new row
carries `"key_env": ""` — the expression yields `None`, and `key_optional: true` lets
it through. The shared factory then only receives additive allowlist entries. The
factory tests you asked for are still added.

### C. Epistemic scope (minor)

Agreed that a fixture or an HTTP status cannot prove why the service accepted or
rejected a request. One nuance: because the cloaking constants are data in the row
rather than code, the staleness you worry about costs a JSON edit and one live request
to re-pin — not a code change. The risk is tracked in §9.2, and the pinning source is
in the row's `_sources`.

---

## Still unverified, and cannot be closed here

- Whether the subscription accepts Diwan's request shape at all (§8).
- Whether `?beta=true` is required (question 1).
- Whether the three per-request ids are required (risk 1; the §10 probe settles it).
- The exact stainless package version for CLI 2.1.332 (only the runtime version was
  extracted from the binary).

## Questions back

1. **`?beta=true`**: required for OAuth Bearer, or not? If not, `path`/`endpoint`
   disappears from the plan.
2. **Cost provenance**: a boolean (`estimated`) on `Usage`, or a separate notional
   field alongside a null `cost`? The first is less invasive; the second cannot be
   mistaken for a charge downstream.
3. **Secret scoping**: is file-level protection (not folder-level) sufficient for your
   issue 2, given `SECRET_PLACES` is prefix-based and the sandbox blanks whole
   directories?
4. **Provider id**: `claude-code` (refs `claude-code:claude-sonnet-5-5`), given it also
   lands in logs and in the replay key. Better name?
