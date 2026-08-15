# 1. What I Built

LegacyFlow is a take-home prototype for discovering and repeatedly executing workflows in legacy financial software. The implementation uses a fictional LegacyCore banking platform rather than a real financial system. RiverBank and Metro expose the same underlying member and account workflow with institution-specific terminology, making the application useful for testing both UI automation and controlled cross-tenant reuse.

The system has two deliberately different execution paths. During discovery, an OpenAI model receives bounded structured observations and proposes one typed action at a time. Surface executes validated actions, and a successful transcript can be compiled into the typed `legacycore.member.lookup_savings_balance` capability. During replay, no model is involved: invocation parameters, ordered locators, output extraction, checkpoints, policy, and runtime handling are all deterministic.

The completed prototype includes:

- a FastAPI/Jinja mock banking application with normal, business-outcome, slow-load, dialog, session-expiry, permission, and risky-confirmation scenarios;
- a generic async Surface contract and Playwright web adapter;
- finite LLM discovery with strict structured decisions and sanitized provider failures;
- typed capability recording, parameterization, validation, versioning, and provenance;
- deterministic replay with structured JSONL evidence and screenshots;
- explicit runtime outcomes and one bounded recovery mechanism;
- origin, route, action, and risk policy;
- same-session human ownership transfer and automation resume validation;
- RiverBank and Metro bindings resolved from one immutable capability;
- deterministic validation, a lightweight five-run stability signal, and an external approval record.

The project is intentionally a reference implementation. It demonstrates the important seams and failure behavior without attempting to provide production identity, infrastructure, remote operator tooling, or real banking connectivity.

# 2. Architecture

## Discovery path

The discovery agent accepts a natural-language goal and a starting URL. It observes the application through Surface, gives the model only bounded structured state, validates the returned decision against a strict Pydantic union, checks deterministic policy, and then executes one action. Finite time/step limits and repeated-failure detection constrain the loop. Each decision and execution result becomes transcript evidence.

The LLM is a discovery-time planner. It does not receive direct Playwright objects, execute code, or bypass Surface and policy. Provider errors are converted into safe structured diagnostics rather than losing the underlying failure or exposing credentials.

## Compilation boundary

A discovery transcript is evidence about one run; it is not itself the reusable workflow. The capability recorder normalizes successful actions into a typed artifact with:

- identity and schema versions;
- vendor/product metadata and discovery provenance;
- declared inputs and outputs;
- parameter references instead of discovered form values;
- deterministic action steps and ordered locator fallbacks;
- output extraction rules;
- a success checkpoint;
- risk classification.

That compilation boundary is what allows replay to validate semantics without consulting the discovery conversation.

## Replay path

Replay loads the base artifact, resolves an optional tenant binding into an immutable in-memory execution contract, validates invocation parameters, and checks policy immediately before each action. The executor sends typed operations to Surface, interprets application state through the runtime detector, performs only explicitly bounded recovery, extracts the declared output, and requires the checkpoint to pass.

Replay returns one of four meaningful categories: success, business outcome, failure, or escalation required. JSONL evidence records the selected locators, policy decisions, tenant overrides, recovery events, runtime states, handoff transitions, outputs, and terminal result under one run ID. Replay imports no OpenAI client and reports zero LLM calls.

## Component boundaries

- **LLM:** semantic planner used only while discovering an unfamiliar workflow.
- **Surface:** portable execution contract that isolates browser-specific details.
- **Capability:** typed, parameterized, reviewable representation of reusable workflow semantics.
- **Replay:** deterministic executor for repeated work.
- **Runtime detector:** exact interpretation of known application states and visible dialogs.
- **Policy:** independent allow/block/confirmation decision boundary.
- **Handoff:** explicit ownership state machine around one retained live Surface.
- **Tenant binding:** small, versioned delta from vendor-level capability semantics.
- **Lifecycle:** external validation, stability, and approval metadata that does not rewrite the artifact.

Keeping these modules separate prevents a change in model prompting from altering replay semantics, a tenant label change from becoming a second capability, or a human escalation from being represented as an ordinary browser exception.

# 3. Key Design Decisions

## LLM only during discovery

An unfamiliar legacy UI benefits from semantic reasoning: controls may be poorly named, workflow structure may be undocumented, and the goal may not map directly to one page. That is where model flexibility is useful. Repeated execution has different requirements. It should not repeatedly pay provider latency and cost, and it should not allow a probabilistic planner to choose a different path for the same validated operation. LegacyFlow therefore spends model reasoning once and converts the result into deterministic inputs.

## Typed capability instead of transcript replay

A transcript mixes observations, reasoning, failures, and concrete discovery values. Replaying it directly would preserve accidental details and make validation difficult. The typed capability instead provides stable semantics: `member_id` is a parameter, locators have explicit fallback order, required outputs have extraction rules, and success has a declared checkpoint. Pydantic rejects malformed or incomplete contracts before browser execution.

## Surface abstraction

Discovery and replay depend on `Surface`, not on Playwright. This keeps locators, observations, and action results serializable and makes the browser adapter replaceable. A future Citrix, remote-desktop, accessibility, or vision-backed adapter could implement the same conceptual operations while retaining capability, policy, runtime, and evidence behavior. The current prototype does not claim those adapters already exist.

## Explicit runtime taxonomy

`success`, `business_outcome`, `failure`, and `escalation_required` are materially different. A member-not-found response means the application completed the search; treating it as a locator failure would trigger the wrong retry or operational response. A dialog or expired session is not necessarily broken automation, but it is unsafe to continue autonomously. The result taxonomy preserves those distinctions for callers and evidence reviewers.

## Conservative recovery

Only slow loading has an automatic recovery path, and it is finite. The executor waits for the next target already declared by the capability; it does not invent selectors, dismiss unknown UI, restart sessions, or call an LLM. This deliberately favors a clear failure or escalation over an unreviewable recovery action.

## External lifecycle metadata

The executable capability's SHA-256 and discovery provenance remain unchanged. Runtime trust is a separate concern, so validation and approval live in an external status record. The artifact can truthfully say it was created as a draft from a particular discovery, while the catalog can truthfully say that exact byte sequence later passed tenant validation and a five-case stability run and is approved for this demonstration.

# 4. Safety & Human Escalation

Policy is evaluated immediately before actions in both discovery and replay. Its reviewable configuration controls allowed origins, application routes, action types, and decisions for read-only, reversible-write, and irreversible risk. Risk classification takes the more conservative of declared and deterministically inferred risk. A model explanation or capability label cannot override the resulting policy decision.

The current system refuses to:

- navigate to a non-allowlisted external origin;
- execute an unsupported action type;
- autonomously perform reversible or irreversible writes requiring confirmation;
- dismiss an unknown dialog before a human sees it;
- pretend that an expired session has been authenticated;
- keep acting while a human owns the live browser;
- resume blindly after human intervention;
- use an LLM as hidden replay recovery or tenant drift repair.

Evidence is designed to avoid unnecessary sensitive state. Form values and raw DOM are not written to policy evidence. Obvious API-key, authorization, password, cookie, token, and secret fields are recursively redacted. Browser cookies, storage, and authorization headers are not part of the evidence models. Screenshots remain a limitation because visible application data could require encryption, access control, and retention policy in a real deployment.

Human intervention retains the existing Surface and browser context/page. Ownership moves through explicit states: `AUTOMATION`, `PAUSED_FOR_HUMAN`, `HUMAN`, and `RETURNING_TO_AUTOMATION`, with terminal completed/aborted states. Illegal transitions are rejected. An automation-owned Surface proxy refuses click, fill, navigate, read, wait, and observe operations while state is `HUMAN`, preventing a race between automation and operator.

When the person returns control, the controller first observes the same live page and validates a reason-specific post-human condition. A resolved dialog may allow replay to continue. A confirmed mock irreversible action must produce the expected completion marker. Returning from session expiry to an unsafe restart point keeps escalation active; it does not manufacture authentication success. Evidence verifies the same browser/context/page identity and run ID across transfer.

# 5. Generalization Strategy

LegacyFlow separates vendor workflow semantics from institution presentation:

```text
Vendor/product semantics
        ↓
Base capability
        ↓
Tenant binding
        ↓
Resolved execution contract
```

The committed capability was discovered on RiverBank. Metro runs the same member lookup and savings-balance workflow without new discovery and without a duplicate full capability. Its typed binding contains only these deltas:

| RiverBank base | Metro specialization |
| --- | --- |
| `Member Search` | `Member Lookup` |
| `Member ID:` | `Customer Number:` |
| `Search Member` | `Find Customer` |
| `View Accounts` | `View Deposit Accounts` |
| `Savings Account` | `Share Savings` |
| `Current Balance` | `Available Balance` |

Resolution validates the capability ID/version, vendor, product, application version hint, and tenant start route before applying overrides. Each changed locator or extraction field produces evidence showing the base and resolved values. The base Pydantic model and artifact bytes remain untouched.

If a binding expects a different base label, version, or route, resolution returns a structured `TenantVariantMismatch` before browser execution. The system does not silently change the binding, fuzzily match a substitute, or ask a model to repair drift.

For many institutions running the same vendor software, this approach could use a durable registry of signed base capabilities and versioned tenant deltas. Shared vendor upgrades would be validated once against explicit bindings and canary cases. Institution-specific differences would remain reviewable configuration rather than independent opaque automations. That future registry and release process are not implemented here.

# 6. What I Would Improve With More Time

- Implement additional Surface adapters for Citrix/remote desktop and accessibility APIs, with screenshot/vision assistance where semantic accessibility state is unavailable.
- Add production identity, operator authentication, RBAC, and separation of duties around risky approvals.
- Sign capability artifacts and binding/status records, with immutable versioned storage and verified provenance.
- Replace local registries with a durable capability/tenant service and explicit approval workflow.
- Encrypt evidence and screenshots, define audit retention, and support scoped retrieval and deletion.
- Add distributed workers and queues with idempotent run coordination, lease handling, and cancellation.
- Build a real operator console for remote same-session control, intervention queues, and audited decisions.
- Add structured telemetry for latency, locator fallback use, recovery, business outcomes, escalations, and policy blocks.
- Detect UI drift through scheduled canary validation and binding/version mismatch signals.
- Support controlled rediscovery that creates a proposed new capability version rather than modifying an approved artifact in place.
- Broaden application/version coverage and validation cases before making any reliability claim.

These improvements would preserve the existing boundaries: LLM reasoning proposes or discovers changes; deterministic validation and human governance decide whether a new version becomes trusted.

# 7. Lessons Learned

Discovery and execution have different reliability requirements. Flexibility is valuable when the path is unknown, but it becomes a liability when an operation is repeated and audited. A clean compilation boundary lets each path use the mechanism appropriate to it.

UI completion is not the same as business success. Member-not-found and permission-denied are valid application outcomes, not browser crashes. Explicitly modeling them prevents inappropriate retry behavior and makes evidence useful to downstream systems.

Human escalation needs to be a state machine, not an exception message. Keeping one browser alive is insufficient unless ownership is explicit, automation is technically excluded during the human interval, and the returned state is observed before resumption.

Tenant differences are often controlled presentation deltas rather than entirely different workflows. Encoding those deltas as typed, version-matched bindings makes reuse auditable and avoids paying for rediscovery at every institution.

Automation in ambiguous states should fail closed. Conservative recovery and structured escalation produce a lower autonomous completion rate than aggressive guessing, but they make behavior explainable and reduce the chance of unsafe action.

Capability provenance and runtime approval answer different questions. Provenance records where executable semantics came from; approval records what validation that immutable version later passed. Combining them would either rewrite history or prevent trust state from evolving.

Finally, evidence is part of the product for high-stakes automation. Run IDs, policy decisions, locator resolution, outcomes, ownership transfers, and integrity records are not debugging leftovers; they are how a reviewer or operator can determine what actually occurred.
