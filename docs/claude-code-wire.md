# How Claude Code talks to the API (reference)

Captured 2026-11-26 from CLI **2.1.332**, interactive mode, Pro subscription, on a Linux
machine. Everything here is measured from real requests, not inferred. Tokens and account
ids were redacted at capture time; nothing machine-specific is kept in this file.

Why it lives here: `claude-code` (the Diwan provider that uses a subscription) only works
while our request looks like this client's. When Anthropic bumps the gate, this is the
file to re-capture from (§8) and the one to diff against.

## 1. Two client modes, two wire shapes

Claude Code derives its identity from how it was started, not from an env var:

| mode | `user-agent` | first system block |
|---|---|---|
| interactive (TUI) | `claude-cli/<ver> (external, cli)` | `You are Claude Code, Anthropic's official CLI for Claude.` |
| `-p` / Agent SDK / unattended | `claude-cli/<ver> (external, sdk-cli)` | `You are a Claude agent, built on Anthropic's Claude Agent SDK.` |

They cannot be crossed. Tested: `CLAUDE_CODE_ENTRYPOINT=cli` and
`CLAUDE_CODE_ENTRYPOINT_ON_REQUESTS=cli` do **not** change `-p` mode — the request still
goes out as `sdk-cli` with the SDK preamble.

`CLAUDE_CODE_ENTRYPOINT` exists and is validated against
`{cli, mcp, sdk-cli, sdk-ts, sdk-py, bench, claude-vscode, claude-code-g…}`.
`CLAUDE_CODE_ENTRYPOINT_ON_REQUESTS` is read only for some entrypoints, and the binary's
own warnings say it is ignored when requests already go out under a name.

**Diwan imitates the interactive pair.** It is the shape the subscription is documented to
require for non-CLI callers, and it is what we measured end to end over several turns.

## 2. Headers, exactly (interactive)

Sent on every `/v1/messages?beta=true` request:

| header | value |
|---|---|
| `authorization` | `Bearer <access token>` — no `x-api-key`, the two modes are exclusive |
| `accept` | `application/json` |
| `user-agent` | `claude-cli/2.1.332 (external, cli)` |
| `x-app` | `cli` |
| `anthropic-dangerous-direct-browser-access` | `true` |
| `anthropic-version` | `2023-06-01` |
| `x-claude-code-session-id` | a uuid, **one per session**, identical across turns |
| `anthropic-beta` | ordered capability list, see §4 |
| `x-stainless-arch` | `x64` |
| `x-stainless-lang` | `js` |
| `x-stainless-os` | `Linux` |
| `x-stainless-package-version` | `0.128.0` |
| `x-stainless-retry-count` | `0` |
| `x-stainless-runtime` | `node` |
| `x-stainless-runtime-version` | `v26.12.1` |
| `x-stainless-timeout` | `600` |

Plus what the HTTP client always adds: `host`, `accept-encoding: gzip, deflate, br, zstd`,
`connection: keep-alive`, `content-length`.

**Not sent** (contrary to a common third-party recipe that generates them):
`x-client-request-id`, `x-anthropic-billing-header`, `cc_version`/`cch`.

The stainless block impersonates the Node/JS SDK the CLI ships with. `x-stainless-os` and
the runtime version are captured, not computed — re-capture on a new machine.

## 3. The identity block is a prefix, not the prompt

Requests carry `system` as an array. Block 0 is always the identity line; block 1 begins
the client's own prompt.

The proof that it is injected rather than part of Claude Code's prompt: the CLI also makes
*side requests* (naming the session, for example) with a completely different prompt —
`"You are naming a coding session so the user can pick it out of a long…"` — and the
identity line is still block 0 there.

**It must be its own block.** Measured against the live API on 2026-11-26
(`claude-sonnet-5-5`, subscription token, this exact header set):

| `system` sent | result |
|---|---|
| absent | `429 rate_limit_error` (message: `Error`) |
| one block: identity + the app's prompt | `429 rate_limit_error` |
| block 0 identity, block 1 the app's prompt | `200` |
| one block: just the identity | `200` |

So folding the line into the caller's prompt fails, and the opaque 429 is what the gate
looks like from outside. An app keeps its own prompt untouched and sends the identity as
a separate first block — `system_prefix` in the provider row does exactly that.

## 4. `anthropic-beta`: a core plus per-request features

Across every captured call, this core is present, in this order:

```
claude-code-20250219,oauth-2025-04-20,interleaved-thinking-2025-05-14,context-management-2025-06-27
```

Feature flags observed on top, by kind of request:

| flag | where it appeared |
|---|---|
| `mid-conversation-tool-changes-2026-07-01` | agent turns (every one) |
| `inline-tools-2026-09-15` | agent turns |
| `advisor-tool-2026-03-01` | agent turns |
| `effort-2025-11-24` | agent turns |
| `afk-mode-2026-01-31` | agent turns |
| `extended-cache-ttl-2025-04-11` | agent turns |
| `thinking-display-updates-2026-08-18` | agent turns (most) |
| `thinking-token-count-2026-05-13` | some agent turns |
| `advanced-tool-use-2025-11-20` | some agent turns |
| `redact-thinking-2026-02-12` | session-naming calls |
| `structured-outputs-2025-12-15` | session-naming calls |

`anthropic-beta` is replaced wholesale, never appended to a client's existing value: an
SDK's own beta string will not contain `oauth-2025-04-20`, and Bearer auth is refused
without it.

For Diwan the rule is: send the core, plus only the flags the request actually uses —
`mid-conversation-tool-changes` when deferred tools are on, `extended-cache-ttl` when a 1h
cache TTL is requested. Sending more is not proven harmful, but nothing here shows it is
needed.

## 5. Request body, as observed

| field | notes |
|---|---|
| `model` | whatever the client is configured with; independent of the cloaking (a non-Claude id was captured with identical headers) |
| `stream` | `true` |
| `max_tokens` | 64000 for a Haiku-class model in the capture |
| `metadata.user_id` | a **JSON string**: `{"device_id":<hex>,"account_uuid":<uuid>,"session_id":<uuid>}` |
| `context_management` | `{"edits":[{"type":"clear_thinking_20251015","keep":"all"}]}` |
| `thinking` | present on agent turns |
| `tools` | the client's own tool set (12–32 entries in captures); irrelevant to the gate |
| `system` | array of blocks, §3 |

Multi-turn wire shapes worth knowing:

- assistant history is replayed as a **string** (`"content": "ok"`), not a block array;
- `role: "system"` messages appear **inside** `messages` (mid-conversation reminders) —
  accepted on this path;
- prompt-caching markers sit on the **last system block and the last assistant message**,
  not on the newest user message;
- `x-claude-code-session-id` stays the same across all of it.

Whether `metadata.user_id` is required for acceptance or billing attribution is
**unknown**. Diwan currently sends neither it nor `context_management`.

## 6. What is *not* known

- Whether the identity line can be dropped. Untested; one live request settles it.
- Whether `metadata.user_id` matters for attribution or rate limits.
- How tool calls and tool results are shaped on the wire in interactive mode. The capture
  stopped before a tool ran (the CLI's bypass-permissions dialog needs a real terminal),
  so the tool-block shapes here are Diwan's own, not observed from the CLI.
- Rate-limit and billing behaviour of a subscription versus an API key.

## 7. Maintenance

Re-capture when any of these happen:

- requests start failing with 401/403/429 after a CLI update;
- a new Claude Code release changes the pinned values (`user-agent`, stainless versions,
  beta list);
- a new model needs a beta the core does not include.

Bump in the provider row: `user-agent` version, `x-stainless-package-version`,
`x-stainless-runtime-version`, and the beta list. All of it is data in
`providers.json`, so a re-pin is a JSON edit plus one live request.

## 8. How to re-capture (offline, nothing leaves the machine)

Goal: see exactly what the client sends without letting the request reach Anthropic.

1. Run a local HTTP server on `127.0.0.1:<port>` that records headers and body and answers
   `400` with an Anthropic-shaped error. Redact `authorization` before writing anything.
2. Point the client at it: `ANTHROPIC_BASE_URL=http://127.0.0.1:<port>`.
3. Backstop so a misconfigured client cannot reach the real API:
   `HTTP_PROXY=http://127.0.0.1:1`, `HTTPS_PROXY=http://127.0.0.1:1`,
   `NO_PROXY=127.0.0.1,localhost`.
4. Authentication without network: export `CLAUDE_CODE_OAUTH_TOKEN` with the profile's
   `claudeAiOauth.accessToken` (`CLAUDE_CONFIG_DIR` selects the profile). Without a token
   the interactive client performs a login check over the network and refuses to start.
5. **Interactive:** start `claude` in a pty, pick a project folder already trusted by that
   profile, wait for the input box, type a message, then a second one, so a session with
   several turns is captured. Print mode (`-p`) is not a substitute: it is the other mode.
6. Read back: for each request, the user-agent, the identity block, `anthropic-beta`, the
   session id, the block types and `cache_control` positions.

Keep the server, the pty harness and any captured output out of this repository; only the
findings belong here.
