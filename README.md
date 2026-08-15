# LegacyFlow

LegacyFlow begins with a small, reproducible simulation of the dated LegacyCore Banking Platform used by fictional credit-union employees. It provides two tenant variants, static member records, deterministic runtime scenarios, and a portable computer-surface abstraction that later workflow-discovery and replay components can safely use without external services or real personal data.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

On Windows PowerShell, activate the environment with `.venv\Scripts\Activate.ps1` instead.

## Run

```bash
uvicorn app.main:app --reload
```

## Tenant URLs

- RiverBank Credit Union: http://127.0.0.1:8000/riverbank/
- Metro Community Credit Union: http://127.0.0.1:8000/metro/

## Test

```bash
pytest
```

## Scenario URLs

- Normal: http://127.0.0.1:8000/riverbank/?scenario=normal
- Member not found: http://127.0.0.1:8000/riverbank/search?member_id=10001&scenario=member_not_found
- Slow load: http://127.0.0.1:8000/riverbank/members/10001/accounts?scenario=slow_load
- Permission denied: http://127.0.0.1:8000/riverbank/members/10001/accounts/savings?scenario=permission_denied
- Unexpected dialog: http://127.0.0.1:8000/riverbank/members/10001/accounts?scenario=unexpected_dialog
- Session expired: http://127.0.0.1:8000/riverbank/members/10001/accounts?scenario=session_expired
- Risky confirmation: http://127.0.0.1:8000/riverbank/members/10001/accounts/savings/maintenance?scenario=risky_confirmation

The same scenario paths work under `/metro/`.

## Surface abstraction

Higher-level automation uses the async `Surface` contract instead of calling Playwright directly. The contract exposes portable actions such as observe, navigate, click, fill, read, wait, and screenshot while the current `PlaywrightWebSurface` privately manages one live Chromium context and page.

Targets are typed, serializable locators with a deterministic primary-to-fallback order. Semantic strategies—role and accessible name, label, placeholder, and visible text—are preferred over CSS, and every successful action reports which locator resolved. A future desktop, vision, or accessibility adapter can implement the same conceptual operations without exposing browser-only objects.

Run the Stage 2 demonstration while the FastAPI application is available at port 8000:

```bash
python scripts/demo_surface.py --base-url http://127.0.0.1:8000
```

Set `LEGACYFLOW_HEADLESS=false` to watch Chromium interact with both tenants.

## LLM discovery

Discovery is the first-run path where a model receives a natural-language goal and bounded `SurfaceObservation`, then chooses one strictly typed action at a time. The LLM is confined to this package: it cannot emit code or access the browser implementation, and it is not used for deterministic replay. Scripted model clients exist only for automated tests; `scripts/discover.py` always constructs the real OpenAI provider.

Set `OPENAI_API_KEY` and optionally `LEGACYFLOW_MODEL` (default `gpt-5.6-terra`). The loop allows at most 15 model steps and 120 seconds by default. Start LegacyFlow, then run:

```bash
python scripts/discover.py \
  --goal "Look up member 10001 and return their current savings balance." \
  --target http://127.0.0.1:8000/riverbank/
```

Add `--headed` to watch the run. Genuine discovery writes `evidence/stage3-discovery.jsonl` and, on success, `evidence/stage3-discovery-final.png`. The JSONL is a bounded discovery transcript, not a reusable capability artifact.

## Capability artifacts

A discovery transcript records what the LLM observed and attempted during one run. It is evidence, not production automation. Stage 4 deterministically normalizes a successful transcript into a typed capability artifact containing a declared input/output contract, executable action steps, ordered surface locators, output extraction instructions, a success checkpoint, risk metadata, and provenance.

Parameterization prevents the discovered member value from becoming reusable workflow data. For the RiverBank example, the fill action stores a typed reference to `member_id`; it does not store `10001` as its action value.

Generate the artifact from the genuine Stage 3 evidence:

```bash
python scripts/build_capability.py \
  --transcript evidence/stage3-discovery.jsonl \
  --capability-id legacycore.member.lookup_savings_balance \
  --input member_id=10001
```

The human-readable result is saved at `capabilities/legacycore.member.lookup_savings_balance.v1.json`. Its top-level schema includes identity and schema versions, application metadata, risk class, typed inputs and outputs, normalized steps, output extractions, a success checkpoint, and discovery provenance. It contains only the source transcript path—not the raw transcript, page contents, provider internals, or secrets.

Deterministic replay is intentionally not implemented in Stage 4.

## Deterministic replay

Discovery uses a model to find a workflow once; replay executes the saved typed capability without a model, prompt, API key, or probabilistic recovery. Invocation parameters are validated before Chromium starts and typed references such as `member_id` are resolved without modifying the artifact. Ordered locators are passed unchanged to the generic Surface, outputs are extracted according to the artifact contract, and the declared success checkpoint must pass.

Start LegacyFlow, then replay the capability with a member other than the discovery record:

```bash
python scripts/replay.py \
  --capability capabilities/legacycore.member.lookup_savings_balance.v1.json \
  --target "http://127.0.0.1:8000/riverbank/?scenario=normal" \
  --param member_id=10002
```

Add `--headed` to watch Chromium. Replay writes structured execution evidence to `evidence/stage5-replay.jsonl` and the verified final screen to `evidence/stage5-replay-final.png`. Removing model decisions from the production path improves predictability, latency, cost, auditability, and reproducibility while retaining the original discovery provenance in the immutable capability artifact.

## Runtime outcomes and recovery

Replay inspects bounded, structured Surface observations after each action. Exact application-state codes become typed business or escalation results, while technical exceptions remain hard failures. Only a finite surface timeout can enter the slow-load recovery policy, which waits for the next declared capability target at most once by default. Recovery never changes locators, dismisses unknown UI, or requests a model decision.

| Runtime category | Current behavior |
| --- | --- |
| Business outcome | `MEMBER_NOT_FOUND` or `PERMISSION_DENIED`; stop and return a valid application result |
| Recoverable condition | `slow_load`; perform a bounded finite wait and continue only if the declared progress target appears |
| Hard failure | Invalid locator, exhausted recovery, extraction failure, or checkpoint failure |
| Escalation condition | Unexpected dialog or expired session; stop and emit `escalation_required` |

`MEMBER_NOT_FOUND` is not a crash: the application completed the search and conclusively reported that no matching member exists. `PERMISSION_DENIED` is likewise an expected application response, distinct from a browser, locator, or extraction failure. An unexpected dialog is not dismissed automatically, and session expiry does not trigger simulated authentication; both produce an escalation signal for a later handoff stage.

The normal replay command is unchanged. Optional `--evidence` and `--screenshot` paths can separate scenario runs, while `--recovery-attempts` configures the bounded limit from zero to three.

## Safety and policy guardrails

Neither a model-proposed discovery action nor a saved capability step is automatically trusted. Immediately before execution, both paths submit typed action metadata to the same deterministic policy engine. The policy returns `allow`, `block`, or `require_confirmation` with a rule ID, risk class, and safe origin/target context; natural-language model reasoning cannot override it.

The reviewable configuration at `policy/default_policy.json` allows HTTP loopback origins, RiverBank and Metro route prefixes, and the current Surface action types. External origins and non-allowlisted routes are blocked before navigation reaches the Surface. Read-only actions may run automatically, while reversible writes and irreversible actions require confirmation. A blocked action is forbidden; confirmation-required means execution stops with `escalation_required` so a later human-control stage can decide what happens next.

Policy evidence excludes form values and page content. A focused recursive redactor replaces obvious API-key, authorization, token, password, cookie, and secret fields with `[REDACTED]`; normal evidence does not capture DOM source, browser storage, cookies, or authorization headers. Screenshots remain useful for failures and escalations, but may contain sensitive data in a real deployment and therefore require controlled access and retention. All records in this demonstration are fictional.

Run the safe risky-action demonstration while LegacyFlow is available locally:

```bash
python scripts/demo_policy.py
```

The script extends the capability only in memory with a test-only irreversible confirmation step. Policy stops before the step reaches the Surface and writes `evidence/stage7-risky-confirmation.jsonl` plus its screenshot. It does not alter the saved capability or implement approval, takeover, or resume controls.

## Human-in-the-loop handoff

Replay can now route policy confirmation, unexpected-dialog, and session-expired escalation signals through one reusable handoff controller. Automation stops instead of guessing because these conditions require judgment or authority that the deterministic capability does not possess. The controller retains the exact existing Surface, Chromium context, page, URL, cookies/session state, run ID, capability context, evidence stream, and current step; it never creates a second browser for the operator.

Control is represented by explicit states rather than booleans:

```text
AUTOMATION
→ PAUSED_FOR_HUMAN
→ HUMAN
→ RETURNING_TO_AUTOMATION
→ AUTOMATION
```

The human may instead move the run from `HUMAN` to `ABORTED` or `COMPLETED`. Illegal transitions are rejected. While the state is `HUMAN`, the automation-owned Surface proxy rejects navigation, clicks, fills, reads, waits, observations, and screenshots, preventing automation and the operator from racing for control.

For an interactive demonstration, start LegacyFlow and run headed Chromium:

```bash
python scripts/demo_handoff.py \
  --scenario risky_confirmation \
  --target "http://127.0.0.1:8000/riverbank/?scenario=risky_confirmation" \
  --headed
```

When replay pauses, use that same Chromium window to perform the simulated human-only action. Return to the terminal and press Enter to return control, or type `abort`. Unexpected-dialog and session-expired demonstrations use the same command with the corresponding `--scenario` and target URL. `ScriptedOperator` is available only to make this exact controller and transition path deterministic in automated tests; it is not a separate replay implementation or an LLM fallback.

After the operator signals resume, the controller first re-observes the retained page while control is returning. Replay resumes only when a bounded reason-specific validation confirms a safe post-human state. If the condition remains unresolved, the session disappears, identity changes, or the operator aborts, automation does not continue. Evidence records the request, ownership transitions, URLs and screenshots before and after the human interval, the operator's resume/abort decision, post-handoff validation, and final replay outcome under one run ID. It records navigation changes but does not claim unobserved individual human clicks. Screenshots may contain visible application information and require production retention and access controls.

A full real-time co-browsing operator console was intentionally not built because it is outside the scope of the take-home; the control-transfer seam itself is real. LLM fallback, production authentication/RBAC, databases, queues, and a WebSocket operator platform remain out of scope.

## Cross-tenant capability reuse

The savings-balance capability was discovered once on RiverBank. Metro does not have a duplicate artifact and does not run discovery. Replay combines the same immutable base capability with a small typed `TenantBinding`: RiverBank passes the base labels through unchanged, while Metro supplies only its four locator-label and two table-extraction differences. Resolution is deterministic, in-memory, auditable, and fails with `TenantVariantMismatch` when a binding does not match the base artifact or target route.

Run the shared artifact against Metro without an API key or model call:

```bash
python scripts/replay.py \
  --capability capabilities/legacycore.member.lookup_savings_balance.v1.json \
  --tenant metro \
  --target "http://127.0.0.1:8000/metro/?scenario=normal" \
  --param member_id=10002
```

Evidence records the binding version, `rediscovery=false`, `llm_calls=0`, and every applied field override before the normal policy, runtime, replay, and handoff layers execute. RiverBank uses the same command with `--tenant riverbank` and applies zero overrides.

## Capability validation and approval

Executable artifact bytes and lifecycle metadata are deliberately separate. The discovered JSON therefore remains `draft` and retains its provenance, while the local capability catalog records deterministic transitions:

```text
draft → validated → approved
```

`validated` requires schema and SHA-256 integrity checks, valid RiverBank and Metro bindings, all configured replay cases, zero critical policy issues, and zero LLM calls. `approved` additionally requires the lightweight stability signal to contain no hard failures, escalations, or output mismatches. Expected business outcomes count as completed application behavior rather than executor crashes.

With LegacyFlow running locally, execute the five bounded cases—RiverBank members 10001/10002/10003 and Metro members 10002/10003—and write approval evidence:

```bash
python scripts/validate_capability.py --base-url http://127.0.0.1:8000
```

This five-run result is a lightweight validation/stability signal, not a claim of statistical certainty or a production reliability platform. Approval is deterministic and does not call a model, rewrite the artifact, repair drift, or weaken policy.
