# Progress

_Last updated: 2026-12-17 (build session 1)_

## Initial state (M0 audit)

* `C:\Users\dhruv\OneDrive\Desktop\DFG` was **empty**: no repository, no `docs/PROGRESS.md`, no `docs/REQUIREMENTS.md`, no prior code.
  Greenfield build following `MASTER_PROMPT.md` (Downloads).
* Reference kit `Transaction-ROI-Kit.zip` extracted unchanged into `reference/` (blueprint, `evaluate.py`,
  `test_reference.py`, `journey.json`, `reversal.json`, 7 packs, `sources.json`).
* Baseline: `python -m unittest` in `reference/` → **13 tests OK**; `python evaluate.py` reproduces observed null,
  +20 %, −20 %, −260 % after reversal.
* Toolchain: Python 3.12.10 (uv venv; system default is 3.14), Node 24.12, npm 11.6, uv 0.11.4, git 2.53.
  **No Docker and no PostgreSQL installed.** PostgreSQL 16.2 runs locally through the `pgserver` wheel
  (loopback-only, trust auth, development/test only). Docker Compose files are provided but **unverified on this machine**.

## Milestones

| Milestone | Status | Evidence |
|---|---|---|
| M0 audit, baseline, requirement map, dev environment | done | this file, `docs/REQUIREMENTS.md`, reference suite 13/13 |
| M1 refund journey: API, worker, UI, totals, correction replay | in progress | engine + DB + worker done (`tests/unit/test_refund_slice_engine.py`, `tests/integration/test_refund_slice_db.py`); API and UI next |
| M2–M8 | outstanding | — |

## Commands run (latest results)

| Command | Result |
|---|---|
| `python -m unittest` (reference/) | 13 passed |
| `.venv/Scripts/python -m pytest tests/unit/test_refund_slice_engine.py` | 7 passed |
| `.venv/Scripts/python -m pytest tests/integration/test_refund_slice_db.py` | 3 passed (real PostgreSQL 16, RLS, runtime roles) |

## Next runnable step

Build the FastAPI application (`apps/api/troi_api`), then the React UI for the slice.

## Status update 2026-12-18 (session paused: usage limit)

Done and verified this session:
- `troi seed --reset --journeys 600` works (fixed membership RLS and experiment status order). The 753 seeded transactions all got their intended labels: success 519, looped 99, wrong 44, errored 37, pending 32, no_answer 22.
- New read models: `GET /v1/losses` (loss categories, drivers labelled as associations) and `GET /v1/operations` (release, channel, team or task; no individual rankings). Search `q` now escapes `_`/`%` correctly.
- The React + TypeScript web app (`apps/web`, Vite) covers all 12 workflows: overview, transactions, receipt, journey, losses, operations, reviews, finance close, scenario lab, experiments, policy studio, sources/imports/connectors/new workspace, and admin. `npm run build` and `tsc --noEmit` are clean.
- Browser-checked in the in-app browser against `troi dev`:
  - M1 overview figures.
  - Receipt and timeline.
  - Dispute (analyst) → correction (reviewer), with ledger reversal and replacement.
  - Statement publish (finance) → late reversal (admin) → reproduce (exact −20%) and bridge (−6.50, −260%, reconciles).
  - Scenario penalty sensitivity.
  - No horizontal overflow at 375/768/1366/1920 px; all form controls labelled.
- Fixed: effect `provenance` object rendering crash; added an error boundary per route.

Remaining (in order):
1. Policy packs: ecommerce, insurance, hospital, supply-chain, voice, professional-services (human-only), plus the industries layers. Each needs fixtures for all labels plus unresolved and missing-evidence paths, and an 8th configuration-only extension test. Pack dirs exist but are empty; the format is in `packages/policies/troi_policies/packs.py`.
2. Connector fixture tests; Python and TypeScript SDKs; LLM judge and classifier interfaces (off by default); benchmark harness; property tests, load scripts, and scripted browser e2e tests.
3. docs/REQUIREMENTS.md (stable IDs), the remaining docs, .env.example/.gitignore, a clean-install verification, and the handoff.
Known gaps: the UI shows user IDs instead of names for "created by"; the topbar health counters refresh only on reload.

### 2026-12-18 demo walkthrough fixes
- Loss share % and active minutes per transaction are now rounded server-side (were raw decimals).
- Operations table: outcome/case-mix columns given a minimum width (rows were ~220 px tall).
- All dates now use the workspace timezone by default (some pages showed browser-local time).
- SPA `index.html` is served with `Cache-Control: no-cache` so a rebuild is picked up without a hard reload.
- Backend suite re-run after the analysis/search changes: 18 passed.
- Observed: after an unclean shutdown, local Postgres crash recovery waits ~30 s on a Windows file lock on `var/pgdata/log`; it then recovers on its own.

### 2026-12-18 policy packs (milestone: seven packs + config-only 8th)
- Six new task packs in `packages/policies/packs/`: ecommerce (order_cancellation), insurance (claim_intake),
  hospital (appointment_reschedule), supply-chain (delivery_exception), voice (address_update) and
  professional-services (contract_review, human only). chat-support (refund_assistance) now also has fixtures.
- Industry layers: healthcare, insurance, logistics, professional_services. No ecommerce layer, so the refund pilot's
  compiled policy (base + chat-support + channel.chat) is unchanged.
- Each pack: policy.json (labels, observed loss from evidence, modelled closure with signed-off estimate and
  reversal, scenario losses, rate cards and labour role), `examples/raw-events.jsonl` + `config.json` (raw envelope
  inputs, normalized by the real normalizer in tests), and 15 fixtures: all five labels, waiting on source coverage,
  open without authority, disputed on contradictory authority, wrong value with missing loss record (unknown amount),
  legitimate repeat, corrected typo, recovered error, multi-intent, late reversal, person-only handling.
- Fixture expectations are hand-written. Evidence-derived amounts are literal; policy parameters use `"configured"`
  so a reviewed re-estimate does not invalidate classification fixtures (the API policy-lifecycle test depends on
  this). `no_flags` expectations added to the runner.
- 8th pack, configuration only: `packages/policies/extensions/telecom-plan-change/` adds task plan_change and a sixth
  label `deferred` with three fixtures; `tests/unit/test_policy_packs.py` proves it runs without code changes.
- Results: `troi fixtures` 105/105; full pytest 47 passed. Mutation check: 111/111 deliberately wrong expectations fail.
- Not done yet: seeded demo workspaces for the new industries (the synthetic generator still only produces refund
  journeys); new workspaces created in the UI receive all packs.

### 2026-12-18 SDKs (Python and TypeScript)
- `packages/sdk-python/troi_sdk` (httpx only; own `pyproject.toml`) and `packages/sdk-ts` (no runtime deps; Node 18+).
  Both: batching by count and bytes, 413 split, exponential backoff with full jitter on network errors and
  408/425/429/5xx, `Retry-After` honoured (capped), other 4xx raised at once, per-event receipts in input order,
  `DeliveryError` with `partial` + `unsent`, an `EventBuffer` (size/age flush, keeps events on failure), local checks
  (no floats, timezone required, amount needs currency), API key never in repr/errors/JSON.
- Idempotency: stable ids, content-derived when missing; both SDKs produce the identical id for the same event
  (shared test vector). Server de-duplication returns the original receipt on redelivery and `conflict` on change.
- API: 429 responses now carry `Retry-After` (seconds until the window frees), exposed via CORS.
- Tests: 16 Python unit tests (scripted transport), 2 integration tests against the real API and PostgreSQL
  (including backoff against a real 429), 11 TypeScript tests (`node --test`), plus a live TypeScript round trip
  against the local dev server (temporary key, revoked afterwards). Full pytest: 65 passed.
- Not done: publishing either SDK to a package registry (not authorized; both are marked private/unpublished).

### 2026-12-18 connectors, AI judge, benchmark, industry demos
- **Connectors** (`packages/connectors`): golden-file tests for all six adapters (Zendesk, Shopify, Retell, OTel GenAI,
  FOCUS, OpenCost), 25 synthetic cases under `packages/connectors/fixtures/` with reviewed `.expected.json`; every
  output must pass the real `canonical()`. The review found and fixed two bugs: money lost trailing zeros
  ("40.00" became "40") and Retell turns could go back in time. Regenerate with `TROI_REGEN_CONNECTOR_FIXTURES=1`.
- **AI judge** (`troi_domain/semantic.py`, `troi_core/judge_providers.py`, `troi_core/services/semantic.py`):
  redacted, money-free requests; transcripts quoted as untrusted data; strict JSON schema with `abstain`; outputs
  rejected on unknown labels, codes, keys or evidence ids; budget checked before any call; every run stored as a new
  `ModelRun`; raw score kept apart from calibrated confidence; escalation for high exposure, uncalibrated or
  low-confidence results. Default method is local and offline (similarity loop detector, then a prototype centroid
  classifier that abstains on near-ties). The LLM path needs both operator config (`TROI_LLM_PROVIDER`, key) and
  the workspace `llm_judge` entitlement; it was not exercised against a paid API. Reviews page shows the advisory
  suggestion and a re-run button; blind audits never get one.
- **Similarity**: Devanagari tokenization fixed (vowel signs split words), request framing ("what is", "tell me",
  "please share") merged into one concept, politeness ignored. Paraphrased asks now match across English, Hinglish
  and Devanagari; different asks ("order number" vs "account number") stay apart.
- **Engine**: `pending.wait_while` + `pending.max_wait` (validated). chat-support pack 1.1.0 waits on a pending
  settlement for up to 10 days instead of routing it to review at once; after that it goes to review.
- **Benchmark**: `troi benchmark` writes `docs/benchmarks/latest.{json,md}` (1200 synthetic journeys, time /
  customer / journey splits with a leakage assertion, bootstrap CIs, net-value error, flat vs measured allocation).
  Rules score 1.0 because packs and generator share a vocabulary; the report calls this a consistency check, not
  accuracy. Transcript-only methods miss every `wrong` case (it needs processor evidence). Business accuracy stays
  unvalidated; no competitor is compared.
- **Industry demos**: `troi seed` now also creates four workspaces (insurance, healthcare, logistics, professional
  services) from each pack's fixtures, about 112 journeys each, with ids scoped per fixture and copy. It is
  idempotent and adds missing workspaces to an existing database. All 480 seeded transactions get their fixture's
  label from events alone.
- Results: full pytest 126 passed; ruff clean except 4 earlier subprocess/try-except warnings in `cli.py` and
  `tests/conftest.py`; mypy clean on changed modules; web build clean.
- Not done: property tests, load scripts, Playwright e2e (needs a browser download), REQUIREMENTS.md with stable IDs
  and the remaining docs, `.env.example`, clean-install check.

### 2026-12-18 small UI fixes
- People are shown by name, not id (reviews, corrections, policies, statements, rate cards, scenarios, experiments),
  via a new `GET /v1/people` (names only, members of the current workspace). Unknown ids show as system, API key or
  former member, with the id in a tooltip.
- Topbar counters refresh after any action, when the tab regains focus and every minute (no reload needed).
- Policy studio suggests the next minor version after the highest version the policy has had (1.0.0 → 1.1.0).
- Late-reversal demo: `GET /v1/demo/reversal` reports whether it was delivered; the button is replaced by a note once
  it has been, and a second delivery returns 409 `already_delivered`.
- `/transactions?outcome=wrong` is accepted as another name for `?label=wrong`.
- Review conflict panel no longer prints an empty "via"; it names the rule only when one matched.
- Verified in the browser on the seeded demo; full pytest 128 passed; web type-check and build clean.
