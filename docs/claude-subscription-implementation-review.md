# Claude subscription implementation review

Reviewed Diwan `8b339b7` and Tarjuman `26fbaa4` on 2026-11-26. Hold the release for findings 1–3. The agreed picker behavior is in the [feature plan](claude-subscription-plan.md).

## 1. P1 — The project mount can expose a masked credential

In `Sandbox.wrap()`, the credential mask is applied before the project bind mount. When the configured profile is inside the project, the later mount covers the mask and can expose the credential. The existing test inspects command arguments, so it passes regardless of which mount takes effect. [Sandbox implementation](../src/diwan/sandbox.py) · [Current test](../tests/test_claude.py)

**Fix and regression test.** Apply credential protection after mounts that could cover it. Put a dummy credential in a temporary profile under a temporary project. Run a subprocess inside the actual sandbox and verify that it cannot read the dummy content while a neighboring ordinary file remains readable. Run the same assertion for a profile outside the project.

## 2. P1 — The public provider factory permits an untrusted destination

Diwan rejects an endpoint override in its router. Tarjuman's public `providers.connect()` still prefers a caller-supplied base URL for the subscription provider, whose adapter attaches an account credential. A direct library caller therefore misses Diwan's protection. [Diwan router](../src/diwan/models.py) · [Tarjuman factory](../../tarjuman/src/tarjuman/providers.py)

**Fix and regression test.** Enforce the subscription provider's destination restriction in Tarjuman itself. Exercise the public factory with an overridden destination, a dummy credential callback, and a mock transport. Assert local rejection, zero callback invocations, and zero outgoing requests. Preserve the existing custom endpoint behavior for ordinary API-key providers.

## 3. P1 — The picker offers only Sonnet on a fresh installation

`choices()` adds one default per provider and filters subscription entries by profile usability. With an empty user model file it contributes only Sonnet. The agreed design calls for a Diwan-maintained list of current Claude models across families, including tier availability and temporary access changes. The existing test only checks for the single default. [Model choices](../src/diwan/models.py) · [Picker test](../tests/test_claude.py)

**Fix and regression test.** Make the maintained list drive the subscription picker in both single-session and Rooms views. With an empty user model file, assert the expected model IDs for two fixture tiers. Include a model temporarily available to both tiers and check that changing the list changes the offered choices. An unusable profile should leave the other providers available.

## 4. P2 — Malformed profile data breaks unrelated providers' pickers

Opening any model picker calls `claude.problem()`. The credential reader calls `.get()` on the decoded JSON before checking its type. In review, both `[]` and `null` raised `AttributeError` while requesting choices for OpenRouter. Invalid UTF-8 also has a separate failure path during the file read. [Credential reader](../src/diwan/claude.py) · [Picker call site](../src/diwan/models.py)

**Fix and regression test.** Treat malformed content as an unavailable profile. Verify that an explicit subscription selection gives a readable credential error and that opening the picker for another provider still works. Cover a JSON array, JSON null, and invalid UTF-8 using temporary files.

## 5. P2 — Session totals can report catalog estimates as spend

Tarjuman fills missing response costs from the Anthropic catalog. Diwan aggregates those numbers across steps, turns, and child agents. As a result, a subscription turn can add an API list-price estimate to the same dollar total as provider-reported charges. Changing only the footer would leave `/cost` and plain output inconsistent. [Catalog cost calculation](../../tarjuman/src/tarjuman/catalog.py) · [Usage aggregation](../src/diwan/agent.py) · [Usage formatting](../src/diwan/present.py)

**Fix and regression test.** Preserve token counts and distinguish reported charges, catalog estimates, and subscription usage before aggregation. Exercise an API → subscription → API session with synthetic usage. Check that the subscription turn contributes its tokens, reported spend equals the sum of the reported API charges, and the TUI, plain output, and `/cost` agree. Existing logs can contain costs of unknown provenance.

## Verification at review time

The selected suites passed: 26 Diwan tests across `test_claude.py`, `test_models.py`, and `test_sandbox.py`, plus 22 Tarjuman tests across `test_subscription.py`, `test_provider.py`, and `test_catalog.py`. The malformed-JSON crash was reproduced separately. The mount-order and destination findings came from source inspection. Verification used fake credentials and local tests. Upstream acceptance and subscription billing attribution remain unverified.
