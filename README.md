<div align="center">
  <a href="https://receipted-obr2.onrender.com/">
    <img src="docs/media/receipted-banner.png" alt="Receipted. Transaction ROI, with receipts. Preview of the workspace overview." width="100%">
  </a>
  <p><strong>Know what happened, what it cost, and what it was worth.</strong></p>
  <p>
    <a href="https://receipted-obr2.onrender.com/"><strong>Open the live demo →</strong></a>
    &nbsp;·&nbsp; <a href="#system-architecture">Architecture</a>
    &nbsp;·&nbsp; <a href="#run-locally">Run locally</a>
    &nbsp;·&nbsp; <a href="#roadmap">Roadmap</a>
  </p>
</div>

A support dashboard can count a refund request as closed even when the processor records a failed refund. The conversation, processor record, and handling cost usually live in separate systems. **Receipted joins them into a transaction receipt** with a verdict, the evidence behind it, a cost breakdown, and its net value. The same engine works for AI-assisted and human-only operations through versioned policy.

## Watch the product

[![Animated walkthrough of Receipted. The cursor filters wrong outcomes, opens a refund receipt, inspects source evidence, and opens the ledger.](docs/media/product-walkthrough.gif)](https://receipted-obr2.onrender.com/)

*This clip uses the actual product and synthetic data. Select **Watch the demo** on the sign-in page for the full 27-step walkthrough, or **Explore as an analyst** to navigate yourself.*

| The receipt explains the verdict | The evidence gives you something to check |
| --- | --- |
| [![A synthetic refund receipt with the outcome, policy rule, and valuation breakdown](docs/media/refund-receipt.png)](docs/media/refund-receipt.png) | [![The same refund's evidence timeline with a source record open](docs/media/refund-evidence.png)](docs/media/refund-evidence.png) |

## What Receipted measures

| Step | What happens | What you get |
| --- | --- | --- |
| **1. Reconstruct the transaction** | Normalize application, processor, usage, and labour events. Deduplicate retries and link related transactions under a journey. | A timeline with source records and ingest receipts. |
| **2. Classify the outcome** | Apply the active policy to classify **success**, **wrong**, **looped**, **errored**, or **no answer**. Cases can stay **pending** when evidence is missing. Conflicts can go to a reviewer. | A verdict, rule, policy version, and supporting evidence. |
| **3. Attribute the economics** | Price measured infrastructure usage and labour time. Allocate shared pools by a configured driver, then apply the benefit or loss justified by the selected evidence basis. | Cost, benefit, loss, and net value postings in a versioned ledger. |
| **4. Explain the return** | Aggregate by journey, channel, team, or time period. Calculate group ROI from summed net value and handling cost. | Comparisons that show coverage and let you drill back to the cases. |

```text
Net value = benefit - loss - handling cost
ROI (%)   = 100 × net value / handling cost
```

**Worked example.** If each failed request costs **$1** to handle and earns no benefit, a wrong outcome with a **$5** penalty gives **−$6 net and −600% ROI**. A loop with a **$10** penalty gives **−$11 net and −1,100% ROI**. These are illustrative inputs. Receipted reports the configured assumptions alongside the figures.

| Evidence basis | What the figures include |
| --- | --- |
| **Observed** | Costs and outcome effects supported by source evidence. |
| **Modelled** | Observed amounts plus approved estimates, such as the configured value of a correctly closed case. |
| **Scenario** | Modelled amounts plus editable assumptions for what-if analysis. |

Population ROI stays unavailable when required inputs are missing. The overview can show a labelled complete-case result with its coverage and the known costs left out. A nonpositive handling-cost denominator leaves ROI undefined.

## System architecture

[![System architecture. Evidence moves from ingestion to PostgreSQL and the worker. The domain engine uses versioned policy, writes to the ledger, and supplies read models for the React workspace.](docs/media/system-architecture.png)](docs/media/system-architecture.png)

<details>
<summary>View the Mermaid architecture diagram</summary>

```mermaid
flowchart TD
    source["Evidence sources<br/>Apps, processors, cloud usage, staff activity"]
    intake["FastAPI intake<br/>SDK events, webhooks, CSV and JSONL imports"]
    normalize["Connectors and normalizer<br/>Canonical event, source receipt, deduplication"]
    evidence[("PostgreSQL<br/>Events, journeys, transactions, job outbox")]
    worker["Python worker<br/>Leased evaluation and refresh jobs"]
    config["Versioned policy packs<br/>Evidence rules, rate cards, effects"]
    engine["Domain engine<br/>Reconstruct facts, decide, price, allocate"]
    ledger[("PostgreSQL<br/>Decisions, append-only postings, statements")]
    reports["Read models and review workflows<br/>Receipts, grouped metrics, scenarios, finance close"]
    web["React workspace<br/>Overview, receipt, evidence, policy studio"]

    source --> intake --> normalize --> evidence
    evidence --> worker --> engine
    config --> engine
    engine --> ledger --> reports --> web
    evidence --> reports
    web -->|"Review decisions and policy changes"| reports

    classDef blue fill:#eaf0ff,stroke:#4166b9,color:#112641
    classDef navy fill:#112641,stroke:#668aca,color:#ffffff
    class intake,normalize,worker,reports blue
    class engine,web navy
```

</details>

The two PostgreSQL blocks show different responsibilities in the same database. The React app calls the FastAPI API. The background worker claims queued jobs with a lease, and tenant-scoped records are protected by PostgreSQL row-level security. The hosted demo uses a Docker image that serves the built SPA and starts the API and worker against Render PostgreSQL.

| Where to look | Responsibility |
| --- | --- |
| [Web app](apps/web/src) · [FastAPI](apps/api/troi_api) | Product screens, authenticated queries, imports, and approval workflows. |
| [Worker](apps/worker/troi_worker) · [Job queue](packages/core/troi_core/jobs.py) | Claims and retries background work for evaluations and other jobs. |
| [Domain engine](packages/domain/troi_domain) | Evidence reconstruction, outcome rules, labour, pricing, shared allocation, ledger, and metrics. |
| [Application services](packages/core/troi_core/services) · [Migrations](migrations/versions) | Persistence, revisions, review, scenarios, finance close, and tenant isolation. |
| [Connectors](packages/connectors) · [Python SDK](packages/sdk-python) · [TypeScript SDK](packages/sdk-ts) | Source adapters and batched event delivery with retries and ingest receipts. |
| [Policy packs](packages/policies/packs) · [Fixture tests](tests/unit/test_policy_packs.py) | Versioned task rules, economic effects, rate cards, and expected outcomes. |
| [Dockerfile](Dockerfile) · [Render blueprint](render.yaml) | Builds and runs the hosted synthetic demo. |

### How corrections stay traceable

A processor can reverse a refund after close. The worker re-evaluates the affected journey using the new evidence. Corrections append reversal and replacement postings, and finance can reproduce a published statement and see the bridge to current results. For disputed outcomes, a reviewer can inspect the evidence and record a decision. Monetary changes follow approval rules.

## One engine across industries

Policies define task types, labels, required evidence, outcome rules, rates, and benefits or penalties. Each shipped task pack includes fixtures. The [telecom plan-change extension](packages/policies/extensions/telecom-plan-change) adds a new task and a `deferred` outcome through configuration.

| Pack | Example transaction |
| --- | --- |
| [Chat support](packages/policies/packs/chat-support) | Refund assistance |
| [E-commerce](packages/policies/packs/ecommerce) | Order cancellation |
| [Insurance](packages/policies/packs/insurance) | Claim intake |
| [Hospital administration](packages/policies/packs/hospital) | Appointment rescheduling |
| [Supply chain](packages/policies/packs/supply-chain) | Delivery exception |
| [Voice operations](packages/policies/packs/voice) | Address update |
| [Professional services](packages/policies/packs/professional-services) | Human-led contract review |

## Run locally

Use **Python 3.12**, **uv**, and **Node.js 22.12+** with npm. The development command starts a loopback PostgreSQL cluster, migrates it, seeds synthetic workspaces, and launches the API and worker. It builds the web app when the bundle is missing.

```bash
git clone https://github.com/DhruvJyotiDas/receipted.ai.git
cd receipted.ai
uv sync --frozen --python 3.12
uv run --frozen troi dev --journeys 200
```

Open [localhost:8000](http://127.0.0.1:8000/) and choose **Explore as an analyst**. The local API docs are at [localhost:8000/v1/docs](http://127.0.0.1:8000/v1/docs). Local demo credentials for password-based roles are written to `var/demo-credentials.txt`.

<details>
<summary><strong>Frontend development and verification commands</strong></summary>

Keep the API running on port 8000. Start Vite in another terminal for hot reload at port 5173.

```bash
npm --prefix apps/web ci
npm --prefix apps/web run dev
```

Run the checks from the repository root.

```bash
uv run --frozen pytest
uv run --frozen troi fixtures
npm --prefix apps/web run build
uv run --frozen troi benchmark --out var/benchmarks
```

</details>

## What is built today

| Area | Implemented |
| --- | --- |
| **Ingestion** | SDK and webhook ingestion, file imports, per-event receipts, and adapters for Zendesk, Shopify, Retell, OpenTelemetry GenAI, FOCUS, and OpenCost. |
| **Operations** | Dashboard, search, transaction and journey receipts, loss investigation, AI and human operations, review queue, and a cursor-led walkthrough. |
| **Finance** | Measured cost attribution, shared cost pools, rate cards, statement reproduction, and a bridge for late changes. |
| **Change control** | Versioned policies, fixtures, approval and activation workflows, scenario analysis, and experiment comparisons. |
| **Verification** | Unit and PostgreSQL integration tests, connector examples, an offline synthetic benchmark, and a live synthetic demo. |

The [benchmark report](docs/benchmarks/latest.md) measures consistency on synthetic data. Customer accuracy still needs independently labelled records from a real pilot.

## Roadmap

| Priority | Next deliverable | How to tell it works |
| --- | --- | --- |
| **1 · Refund pilot** | Connect one support system and payment processor. Add usage and labour data for a representative period. | Reconcile attributed costs to the source totals and compare a sample of verdicts with operator labels. Publish coverage and unresolved cases. |
| **2 · Setup and demo isolation** | Add guided source and rate mapping, then give prospects isolated synthetic workspaces. | A new user can reach a first receipt without a setup call, and guest edits stay within their workspace. |
| **3 · Weekly loss review** | Summarize the biggest changes in losses by channel, team, or release, with links to the receipts behind them. | An operations lead can identify a driver to investigate and open the affected cases from the report. |
| **4 · Broader pilots** | Apply the same onboarding and validation process to claims, scheduling, and other workflows. | Add a workflow by shipping a policy pack and source mapping with fixtures. |

The original [planning brief](reference/Product-Blueprint.md), [refund demo data](demo/refund_journey), and [engineering progress notes](docs/PROGRESS.md) provide more implementation context.
