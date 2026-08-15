# 1. Architecture

LegacyFlow is a small vertical slice for turning an unfamiliar legacy-software workflow into a reusable, reviewable automation. The end-to-end flow is:

```text
natural-language goal → LLM discovery → Surface abstraction
→ successful discovery transcript → typed capability recorder
→ immutable capability artifact → tenant resolution → policy
→ deterministic replay → runtime detection
→ business outcome / recovery / failure / human escalation → evidence
```

The discovery and replay paths are intentionally different. On the **discovery path**, an LLM may use semantic reasoning to navigate an unfamiliar workflow. It receives bounded structured observations and proposes one strictly validated action at a time; it never receives direct browser objects or bypasses policy. A successful run produces transcript evidence that the recorder can compile.

On the **replay path**, there is no LLM decision loop. Replay combines the immutable artifact with typed parameters and an optional tenant binding, then executes explicit locators in declared order. It checks policy before actions, detects known runtime states, extracts typed outputs, and requires a success checkpoint. The result and supporting events are written as evidence.

The module boundaries reflect that flow. `surface/` defines portable observation and action contracts, with Playwright as the web implementation. `discovery/` contains the finite model-guided planner. `capability/` owns the typed schema, recorder, and validation. `tenant/` validates and applies versioned presentation deltas. `policy/` independently decides whether an action is allowed. `replay/` executes resolved contracts without a model. `runtime/` classifies application states and bounded recovery. `escalation/` owns same-session human transfer. `lifecycle/` tracks validation and approval outside artifact bytes.

This is modular without being infrastructure-heavy: each reliability boundary has one local responsibility and explicit typed data, while the prototype still uses one concrete web adapter, local artifacts, and direct execution rather than services, queues, or a platform layer.

# 2. Artifact schema

The reusable artifact is `legacycore.member.lookup_savings_balance`, artifact version `1.0.0` and schema version `1.0`. It declares one required input, `member_id:string`, and one required output, `savings_balance:currency`, together with `read_only` risk metadata and discovery provenance.

Its body contains normalized, ordered steps. Each target has a primary locator and ordered fallbacks, so resolution is deterministic and reviewable. Fill values use parameter references instead of concrete discovery data. In particular, the member ID used during discovery, `10001`, does **not** remain hard-coded in the reusable fill action: that action refers to the `member_id` invocation parameter. The output extraction contract identifies the savings row and current-balance column, and the success checkpoint requires the typed `savings_balance` output to be available from a visible target.

The raw LLM transcript is not the capability. A transcript contains observations, proposed actions, failures, reasoning context, and values from one run. Replaying it would preserve accidental details and make the contract difficult to validate. The recorder instead compiles successful behavior into stable semantics: declared inputs and outputs, parameterized values, supported action types, locator bundles, extraction rules, checkpoint, risk, versions, and provenance. Schema validation can therefore reject malformed automation before browser execution.

The executable artifact remains immutable after recording. Its provenance can truthfully describe the discovery that created it, while lifecycle state changes independently as that exact byte sequence is validated or approved. External lifecycle records avoid rewriting execution semantics merely because operational trust changed, and allow integrity checks to bind an approval to a specific artifact hash.

# 3. Determinism & error handling

Replay is a function of the artifact, optional validated tenant binding, and typed invocation inputs. It has no OpenAI dependency and reports zero LLM calls. For each action it tries the primary locator followed by fallbacks in declared order; it does not use fuzzy learning, invent selectors, or ask a model to repair the run. It then performs the declared output extraction and accepts success only when the checkpoint passes.

The verified values show parameterization across runs: discovery used `10001` and returned `$5,231.42`; deterministic replay used `10002` and returned `$8,421.10`, and used `10003` and returned `$12,505.63`.

Runtime results use four distinct categories:

- `success`: the output contract and checkpoint passed.
- `business_outcome`: the application completed meaningfully but could not produce the requested value. `MEMBER_NOT_FOUND` and `PERMISSION_DENIED` are examples. A missing member is not a system crash: the search worked and returned a valid domain result, so retrying locators would be misleading.
- `failure`: deterministic execution could not satisfy its contract. A broken locator exhausts its finite bundle and returns a hard `TargetNotFoundError`.
- `escalation_required`: autonomous continuation is unsafe. An unexpected dialog and an expired session both stop replay for a human decision.

Slow loading has one deliberately narrow recovery: wait once, with a finite timeout, for the next artifact-declared target. The verified slow-load case recovered in that single attempt and succeeded. Retries are finite and conservative because repeated or speculative actions can duplicate work, conceal drift, or cross a safety boundary. Unknown conditions fail or escalate rather than becoming unreviewed behavior.

# 4. Heterogeneity & multi-tenant

The target environment may include modern web applications, legacy web pages, weak DOMs, and desktop or Citrix-style surfaces. Discovery, replay, policy, and evidence depend on the `Surface` contract rather than Playwright directly. `PlaywrightWebSurface` is the implemented adapter. Future `DesktopSurface`, `AccessibilitySurface`, or `VisionSurface` adapters could provide equivalent observations and operations where DOM semantics are unavailable; they are not implemented in this prototype.

Tenant reuse separates vendor workflow semantics from institution presentation:

```text
base LegacyCore capability + TenantBinding → resolved execution contract
```

RiverBank is the base presentation; Metro specializes the same workflow through these explicit deltas:

| RiverBank | Metro |
| --- | --- |
| Member Search | Member Lookup |
| Member ID: | Customer Number: |
| Search Member | Find Customer |
| View Accounts | View Deposit Accounts |
| Savings Account | Share Savings |
| Current Balance | Available Balance |

Metro used the same base capability: there was no complete duplicate artifact and no Metro discovery (`rediscovery=false`, LLM calls `0`). Resolution deterministically checks capability ID and version, vendor, product, application-version hint, and tenant route before applying locator and extraction overrides. If a binding's expected base value or product version does not match, execution stops before browser actions with `TenantVariantMismatch`; replay does not fuzzily adapt or invoke a model.

Conceptually, institutions running the same vendor product could share signed, versioned base capabilities while keeping small reviewable tenant bindings for terminology and presentation differences. That demonstrates the scaling boundary without pretending this take-home includes a production tenant registry, release service, or fleet-wide validation system.

# 5. Escalation & handoff

Automation stops on an unexpected dialog, session expiry, a risky or irreversible action requiring confirmation, or any unresolved condition that cannot be handled by an explicit bounded rule. Handoff is an ownership protocol, not merely an exception:

```text
AUTOMATION → PAUSED_FOR_HUMAN → HUMAN
→ RETURNING_TO_AUTOMATION → AUTOMATION
```

The same-session requirement is essential. The browser, context, and page remain alive while ownership changes, preserving application state and allowing evidence to verify session identity. While `HUMAN` owns the session, the automation-facing surface rejects observations and actions, preventing concurrent clicks or navigation. The operator may also abort instead of returning control.

In the verified manual demonstration, automation reached an irreversible mock confirmation and policy refused to perform it automatically. Ownership transferred to a human while the same Chromium browser, context, and page remained active. The human manually performed the confirmation and returned control. Automation then re-observed the live surface, validated the expected post-human condition, resumed with policy still active, and completed with zero LLM calls.

Re-observation is mandatory because human intervention may leave the page somewhere replay cannot safely continue. For example, session expiry is not converted into authentication success merely because control was returned. A production remote co-browsing or operator console was intentionally not implemented; the prototype demonstrates the underlying same-session ownership and validation semantics.

# 6. Safety

Safety is enforced by a deterministic policy layer outside model reasoning. For every relevant action it returns `allow`, `block`, or `require_confirmation` based on allowed origins, allowed routes, allowed actions, and the action's risk classification: `read_only`, `reversible_write`, or `irreversible`.

The balance-lookup capability is read-only and allowed. Navigation to a non-allowlisted external origin is blocked before browser execution. Irreversible operations require explicit human confirmation. Policy remains active through and after handoff, and neither an LLM explanation nor artifact metadata can override its decision. This keeps discovery flexibility subordinate to an inspectable enforcement boundary.

Structured diagnostics and evidence recursively redact API keys, Authorization values, passwords, cookies, access and refresh tokens, and other named secrets. Sensitive headers and browser storage are not intentionally captured. Screenshots are a remaining exposure surface because visible application data can appear in pixels; a production system would need encrypted storage, access controls, retention limits, and audited retrieval. The demo is therefore not claimed to be production-secure.

# 7. Cuts

The project intentionally does not include production banking-system access, production authentication or RBAC, real financial transactions, a production tenant registry/database, distributed queues or workers, Kubernetes, AWS infrastructure, a remote co-browsing console, a desktop/Citrix adapter, automatic LLM fallback during replay, automatic drift repair, a large UI/dashboard, or a statistical reliability platform.

These are deliberate cuts, not hidden assumptions. The assignment calls for a small, correct, well-reasoned vertical slice; adding premature production infrastructure would obscure the core claims being tested: bounded discovery, typed compilation, deterministic replay, explicit policy, structured failure, human ownership, and cross-tenant reuse.

With more time, the next work would be desktop and vision adapters; a durable, signed capability and binding registry; encrypted evidence; production identity and RBAC; a remote operator console; drift and canary validation; production telemetry; and controlled rediscovery workflows that propose a new reviewed artifact version rather than mutating an approved capability or silently repairing replay.
