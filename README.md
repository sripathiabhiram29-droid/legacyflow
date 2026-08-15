# LegacyFlow

LegacyFlow is a prototype computer-use automation system for legacy financial software. It uses an LLM only to discover an unfamiliar workflow; a successful discovery is compiled into a typed capability that later runs deterministically without an LLM.

**Discover once → compile → replay deterministically**

The take-home implementation uses a fictional LegacyCore banking application to demonstrate runtime classification, bounded recovery, safety policy, same-session human handoff, cross-tenant reuse, and deterministic capability approval. It is a reference architecture, not a production banking system.

## Why this exists

Legacy enterprise work often lives behind dated, tenant-configured user interfaces without reliable APIs. A model can help interpret an unfamiliar interface once, but using a model for every repeated operation adds cost, latency, and nondeterminism. LegacyFlow separates those reliability requirements: semantic reasoning belongs in discovery, while production-style repetition uses a validated executable contract.

The sample goal is intentionally narrow: look up a fictional member and return the current savings balance. RiverBank is the discovery tenant; Metro runs the same vendor workflow with different terminology.

## Design thesis

- Use an LLM as a bounded discovery-time planner, not a replay engine.
- Compile successful actions into a typed, parameterized capability instead of replaying a conversation.
- Execute every repeated step through a portable `Surface` boundary and deterministic policy.
- Treat success, business outcomes, technical failures, and escalations as distinct results.
- Fail closed when state is ambiguous; transfer the same live session to a human when judgment or authority is required.
- Model tenant variation as explicit deltas from one vendor capability rather than rediscovering every institution.

## Architecture

```mermaid
flowchart TB
    subgraph D["DISCOVERY PATH — LLM permitted"]
        G["Natural-language goal"] --> A["Discovery agent"]
        A <--> L["OpenAI Responses API"]
        A --> S1["Surface"]
        S1 --> UI1["Legacy application"]
        A --> T["Successful transcript"]
        T --> R["Capability recorder"]
        R --> C["Typed capability artifact"]
    end

    subgraph P["REPLAY PATH — LLM prohibited"]
        C --> B["Tenant binding resolution"]
        B --> E["Resolved execution contract"]
        E --> Y["Policy: origin, route, action, risk"]
        Y --> X["Deterministic replay"]
        X --> S2["Surface"]
        S2 --> UI2["Legacy application"]
        X --> D2["Runtime detector"]
        D2 --> O["Success / business outcome / bounded recovery"]
        D2 --> H["Same-session human handoff"]
    end

    C --> V["Validation and stability"]
    V --> Q["External lifecycle: draft → validated → approved"]
```

The `Surface` interface is the execution boundary for both paths. Playwright is one adapter; the higher layers do not receive browser internals.

## What is implemented

- Fictional multi-tenant LegacyCore web application with normal and exceptional scenarios.
- Generic async Surface contract with semantic locators and deterministic fallback order.
- Real OpenAI-driven discovery with strict typed decisions, finite limits, and sanitized provider errors.
- Typed, parameterized capability schema with outputs, extraction rules, checkpoints, and provenance.
- LLM-free replay with invocation validation and append-only JSONL evidence.
- Runtime taxonomy for `success`, `business_outcome`, `failure`, and `escalation_required`.
- One bounded slow-load recovery path; unknown dialogs and expired sessions are not guessed through.
- Origin, route, action, and risk policy applied before discovery and replay actions.
- Explicit same-session automation/human ownership state machine and post-handoff validation.
- RiverBank/Metro tenant bindings, immutable resolution, and structured mismatch failures.
- Separate validation/stability metadata and deterministic `draft → validated → approved` lifecycle.

## Quick start

LegacyFlow requires Python 3.11 or newer. It was finalized with Python 3.13.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

Start the fictional application:

```bash
uvicorn app.main:app --reload
```

RiverBank is available at `http://127.0.0.1:8000/riverbank/`; Metro is at `http://127.0.0.1:8000/metro/`. No Docker setup is included or required.

## Demo

With the application running, use the single reviewer demo. It writes temporary execution artifacts outside the repository and verifies that the capability bytes do not change.

```bash
unset OPENAI_API_KEY
python scripts/demo.py
```

The demo covers:

1. RiverBank deterministic replay: member `10002` → `$8,421.10`.
2. Metro reuse: member `10003` → `$12,505.63`, `rediscovery=false`.
3. `MEMBER_NOT_FOUND` as an expected business outcome rather than a crash.
4. One finite slow-load recovery attempt.
5. An irreversible policy decision producing `require_confirmation`.
6. The approved five-run lifecycle/stability summary.

Check prerequisites without launching Chromium:

```bash
python scripts/demo.py --check
```

## Discovery vs replay

Discovery is the only normal path that requires OpenAI. The agent observes bounded structured UI state, asks the model for one strictly typed decision, validates policy, executes through Surface, and records the successful action. Finite step/time limits and stuck detection prevent an unbounded loop.

```bash
export OPENAI_API_KEY="<your-key>"
export LEGACYFLOW_MODEL="gpt-5.6-terra"

python scripts/discover.py \
  --goal "Look up member 10001 and return their current savings balance." \
  --target "http://127.0.0.1:8000/riverbank/?scenario=normal"
```

A successful transcript can be normalized with `scripts/build_capability.py`. The committed capability at `capabilities/legacycore.member.lookup_savings_balance.v1.json` stores a typed `member_id` parameter reference rather than the discovery value.

Replay never asks a model for the next step and works with the API key removed:

```bash
env -u OPENAI_API_KEY python scripts/replay.py \
  --capability capabilities/legacycore.member.lookup_savings_balance.v1.json \
  --tenant riverbank \
  --target "http://127.0.0.1:8000/riverbank/?scenario=normal" \
  --param member_id=10002

env -u OPENAI_API_KEY python scripts/replay.py \
  --capability capabilities/legacycore.member.lookup_savings_balance.v1.json \
  --tenant metro \
  --target "http://127.0.0.1:8000/metro/?scenario=normal" \
  --param member_id=10003
```

## Runtime outcomes and recovery

| Result | Meaning | Current behavior |
|---|---|---|
| `success` | Output extraction and checkpoint succeeded | Return typed outputs |
| `business_outcome` | Application conclusively answered without the requested data | Return `MEMBER_NOT_FOUND` or `PERMISSION_DENIED` |
| `failure` | Validation, binding, locator, extraction, checkpoint, or surface failed | Stop with structured diagnostic evidence |
| `escalation_required` | Automation cannot safely decide or lacks authority | Request same-session human intervention when configured |

Slow loading is the only automatic recovery. A Surface timeout may trigger a finite wait for the next declared target; the policy never invents a locator, changes the workflow, dismisses an unknown dialog, or invokes an LLM fallback.

## Safety and human control

Every proposed discovery action and replay step passes the same deterministic policy. The default configuration allowlists loopback origins, RiverBank/Metro routes, supported actions, and risk behavior. Read-only actions may proceed; reversible and irreversible writes require confirmation. External navigation is blocked before a browser starts.

Evidence redacts obvious credential fields and omits cookies, browser storage, authorization headers, raw DOM, and form values. Screenshots are useful audit artifacts but would require controlled retention and access in a real deployment.

The manual handoff demonstration is intentionally separate from the automated reviewer demo:

```bash
unset OPENAI_API_KEY

python scripts/demo_handoff.py \
  --scenario risky_confirmation \
  --target "http://127.0.0.1:8000/riverbank/?scenario=risky_confirmation" \
  --headed
```

Automation reaches the irreversible mock step, policy refuses autonomous execution, and ownership moves `AUTOMATION → PAUSED_FOR_HUMAN → HUMAN`. The person uses that same Chromium page/context, then presses Enter in the terminal. The controller re-observes the page before returning ownership and continuing; policy remains active for subsequent steps. Automation actions are rejected while `HUMAN` owns control, and tests verify identical browser/context/page identity before and after handoff. Session expiry never pretends that authentication was restored.

This is a real control-transfer seam, not a production remote co-browsing console.

## Cross-tenant reuse

The base capability was genuinely discovered on RiverBank. Metro uses that same artifact plus a typed binding—no Metro discovery and no duplicate complete capability.

| RiverBank base | Metro override |
|---|---|
| `Member Search` | `Member Lookup` |
| `Member ID:` | `Customer Number:` |
| `Search Member` | `Find Customer` |
| `View Accounts` | `View Deposit Accounts` |
| `Savings Account` | `Share Savings` |
| `Current Balance` | `Available Balance` |

Resolution validates vendor, product, application version, capability version, and start route. It creates an immutable in-memory execution contract and records each applied field override. A mismatch fails before execution with `TenantVariantMismatch`; there is no fuzzy matching, automatic learning, or LLM drift repair.

## Capability lifecycle and stability

The executable artifact remains byte-for-byte unchanged and still carries its discovery-time `draft` provenance. A separate local catalog records runtime trust:

The artifact’s `draft` field records immutable discovery-time provenance; operational trust is tracked separately in the lifecycle registry so approval does not mutate executable bytes.

```text
draft → validated → approved
```

Validation requires schema and SHA-256 integrity, both required tenant bindings, configured deterministic replay cases, zero critical policy issues, and zero LLM calls. Approval additionally requires a lightweight stability signal with no hard failures, escalations, or output mismatches.

The committed signal ran five cases—RiverBank `10001`, `10002`, `10003` and Metro `10002`, `10003`—with 5/5 successful executions. Five runs demonstrate the mechanism; they do not establish statistical reliability.

## Evidence

Representative evidence is indexed here so reviewers do not need to inspect every artifact:

| Demonstration | Structured evidence | Screenshot |
|---|---|---|
| Real LLM discovery | [`stage3-discovery.jsonl`](evidence/stage3-discovery.jsonl) | [`stage3-discovery-final.png`](evidence/stage3-discovery-final.png) |
| Deterministic replay | [`stage5-replay.jsonl`](evidence/stage5-replay.jsonl) | [`stage5-replay-final.png`](evidence/stage5-replay-final.png) |
| Slow-load recovery | [`stage6-slow-load.jsonl`](evidence/stage6-slow-load.jsonl) | [`stage6-slow-load.png`](evidence/stage6-slow-load.png) |
| Business outcome | [`stage6-member-not-found.jsonl`](evidence/stage6-member-not-found.jsonl) | [`stage6-member-not-found.png`](evidence/stage6-member-not-found.png) |
| Policy confirmation | [`stage7-risky-confirmation.jsonl`](evidence/stage7-risky-confirmation.jsonl) | [`stage7-risky-confirmation.png`](evidence/stage7-risky-confirmation.png) |
| Same-session handoff | [`stage8-risky-handoff.jsonl`](evidence/stage8-risky-handoff.jsonl) | [`before`](evidence/stage8-risky-before-handoff.png) / [`after`](evidence/stage8-risky-after-handoff.png) |
| Metro reuse | [`stage9-metro-replay.jsonl`](evidence/stage9-metro-replay.jsonl) | [`stage9-metro.png`](evidence/stage9-metro.png) |
| Tenant mismatch | [`stage9-metro-variant-mismatch.jsonl`](evidence/stage9-metro-variant-mismatch.jsonl) | Pre-browser failure; no screenshot |
| Stability | [`stage10-stability.json`](evidence/stage10-stability.json) | Per-case artifacts in [`stage10-validation-runs/`](evidence/stage10-validation-runs/) |
| Approval | [`stage10-approval.json`](evidence/stage10-approval.json) | External status in [`capability_registry/`](capability_registry/) |

Historical JSONL may contain absolute local evidence paths captured during genuine runs. Those paths are provenance, not commands; all reviewer-facing commands are portable and repository-relative.

## Tests

```bash
pytest
```

The final suite contains 169 tests spanning the application, Surface contract, discovery, capability recording, replay, runtime classification, recovery, policy, handoff, tenant resolution, and lifecycle approval. Browser integration tests start loopback-only servers and use Playwright Chromium.

## Repository structure

```text
app/                  FastAPI application entrypoint
legacy_bank/          fictional multi-tenant LegacyCore application
surface/              portable UI interaction abstraction
discovery/            bounded LLM-driven workflow discovery
capability/           typed capability schema and recorder
capabilities/         immutable executable artifact
replay/               deterministic LLM-free executor
runtime/              outcome detection and bounded recovery
policy/               origin, route, action, and risk policy
escalation/           same-session human ownership transfer
tenant/               typed tenant bindings and resolution
lifecycle/            validation, stability, and approval rules
capability_registry/  external lifecycle metadata
scripts/              discovery, replay, validation, and demos
tests/                automated test suite
evidence/             JSON/JSONL and screenshot evidence
```

## Limitations

- The browser adapter targets conventional web pages; there is no Citrix, remote-desktop, accessibility, or vision adapter.
- Policy configuration, tenant bindings, and lifecycle records are local files without production identity, signing, RBAC, or durable storage.
- Handoff is a headed-browser plus terminal flow, not a remote operator platform.
- Risk inference is deliberately narrow and deterministic.
- Stability is a five-case engineering signal, not an SLO or statistical guarantee.
- Evidence screenshots can contain visible application information and lack production encryption/retention controls.
- There is no automatic drift repair, LLM replay fallback, distributed worker queue, or real banking integration.

## Design choices / non-goals

LegacyFlow is intentionally scoped around the discovery-to-capability seam. It does not attempt to be an enterprise RPA platform, production authentication system, workflow marketplace, or autonomous recovery engine. Failing closed, preserving typed provenance, and making evidence reviewable take priority over maximizing unattended completion.

## Report

The engineering rationale, safety analysis, generalization strategy, and improvement roadmap are in [`REPORT.md`](REPORT.md).

## Reproduce the submission

```bash
# Terminal 1
source .venv/bin/activate
uvicorn app.main:app --reload

# Terminal 2
source .venv/bin/activate
unset OPENAI_API_KEY
python scripts/demo.py

# Tests
pytest
```

Manual same-session handoff:

```bash
source .venv/bin/activate
unset OPENAI_API_KEY
python scripts/demo_handoff.py --scenario risky_confirmation --headed
```
