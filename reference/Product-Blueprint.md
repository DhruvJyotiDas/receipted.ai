# A transaction ledger for AI and human work

**Product and engineering blueprint · 17 December 2026 · Revision 1**

An operations lead should be able to open one request, see what actually happened, trace every charge and benefit to evidence, and ask whether a different workflow would have performed better. A finance lead should be able to reproduce yesterday's report after prices and policies change.

## 01 · Product decision

**Start with e-commerce support teams that use both automation and people.** Select one workflow with an independent record of the result, such as refunds. A payment record lets us check whether an agent actually fulfilled its promise. Human follow-up and retries make the costs visible. The same data model should handle an administrative case that never involved a chatbot.

This is a proposed entry market. We have no customer data, confirmed willingness to pay, throughput requirement, staffing commitment or production measurements. All financial amounts, schedules and targets below are design assumptions. The scope stays cross-industry. Prove portability with a second, entirely human workflow before investing in more integrations.

### The first decision the product should change

A team wants to know when to hand a repetitive chat to a person. Compare **net value per eligible request** under the existing policy and an earlier handoff. Include failed attempts, follow-up contact, staff time and lost or recovered value. A cheaper model can generate more downstream work. A more expensive one can be uneconomic even if its answers look better.

| User | Recurring question | Deliverable |
|---|---|---|
| Head of support, primary buyer | Which failure should my team fix first? | Weekly review of avoidable losses with example cases and an owner |
| Finance partner, approver | Which dollars reconcile to source records? | Reconciliation, policy history, assumptions and an export |
| AI or platform engineer | Which release changed behaviour? | Evidence timeline with trace links and a regression dataset |
| Quality reviewer | Was this actually wrong? | Redacted evidence, conflicting signals and a recorded decision |
| Operations analyst | Would another handoff rule help? | Replay of historical labels, then a controlled pilot for behaviour changes |

### Discovery and stop conditions

1. Interview 5 operations leaders, 3 finance analysts and 4 integration engineers. Ask each for the last disputed automation savings report, the source records they checked, the decision it affected and the time they spent. Ask what their existing software already does.
2. Request two consented, de-identified historical exports. Look for stable joins across request, support record, final outcome and human effort. Compare a sample of 50 links with manual review. Record missingness by channel. A successful join by itself cannot prove correctness.
3. Offer a read-only pilot on one queue. Deliver 20 expensive cases, a reconciliation sheet and one proposed workflow experiment. Ask finance to sign off on sources, assumptions and what would justify paying.
4. Stop or change the entry market if teams lack lawful access to outcome records, cannot identify a decision owner, or already get equivalent evidence in one working day. If only labour time is missing, run a time study and report ranges. If settlement evidence is missing, sell the initial analysis as process costing only.

## 02 · What existing products establish

These are public capabilities, as documented by the vendors or project authors. The last column describes a procurement or benchmark test. It does not claim a vendor failed it. Versions, editions, bespoke implementations and contracts may change the result.

| Product or project | Documented overlap | What to test with identical data |
|---|---|---|
| [FlowX.AI • ROI Hub](https://www.flowx.ai/platform/roi-hub) and [FlowX.AI • VERA paper](https://research.flowx.ai/papers/vera.pdf#page=4) | Calibrates per-run estimates against human work, links outcomes to agents, grades evidence and discusses controlled comparisons. | Can a human-only transaction and a later cross-vendor reversal use the same policies? |
| [SAS • Individual transaction profitability](https://documentation.sas.com/api/collections/prftmncdc/2.42/docsets/prftmngs/content/prftmngs.pdf?locale=en#page=7) | Associates costs and revenue with individual transactions and calculates profit or loss. | Feed in a semantic loop, a human rescue and a disputed result. How much custom preparation is required? |
| [IBM • Human and automation costs](https://www.ibm.com/docs/en/process-mining/2.2.0?topic=settings-role-costs) | Combines standard activity costs with working time and role rates. Supports different approaches for manual and automatic work. | Replace average effort with overlapping measured work sessions and effective-dated costs. |
| [Microsoft • Case metrics & loops](https://learn.microsoft.com/en-us/power-automate/minit/case-overview-statistics) | Case metrics include costs, rework, loops and self-loops. | Separate necessary repeat verification from a paraphrased chatbot loop. |
| [Celonis • Payment term app](https://docs.celonis.com/en/editing-views-for-the-object-centric-payment-term-checker-app.html) | Its payment-term app tracks mismatches, their disposition and potential value. | Reuse the same evaluator across unrelated operations with a controlled policy update. |
| [Dynatrace • Business Flow](https://docs.dynatrace.com/docs/observe/business-observability/business-flow) | Correlates business events into flows and monitors delays and exceptions. | Reconcile one flow against shared compute, agent effort and individual settlement records. |
| [UiPath • Business ROI Queues](https://docs.uipath.com/insights/automation-suite/2024.10/user-guide/business-roi-queues) | Calculates queue savings from human time assumptions, transaction counts and hourly rates. | Include failed work, rescue effort and changes in the mix of cases. |
| [Microsoft • Copilot Studio savings](https://learn.microsoft.com/microsoft-copilot-studio/analytics-cost-savings) and [Oracle • Agent value](https://docs.oracle.com/en/cloud/saas/fusion-ai/26b/aiaas/view-the-measured-value-of-agents.html) | Support savings estimates per run. Copilot Studio also offers tool-level setup. | Compare estimates against actual reversals, corrections and unverified outcomes. |
| [CloudZero • Unit economics](https://docs.cloudzero.com/docs/unit-economics) | Uses spend divided by business units, with dimensional breakdowns. | Distinguish two orders in the same group when one consumed ten times the resources. |
| [Skan • Cost per successful task](https://www.skan.ai/blogs/process-metrics-for-ai-agents) | Its published guidance relates failed attempts and human baselines to successful task cost. | Request a live export of per-request evidence and cost assignments. Guidance alone does not establish implementation. |
| [Langfuse • Metrics](https://langfuse.com/docs/metrics/overview) and [Langfuse • Cost tracking](https://langfuse.com/docs/observability/features/token-and-cost-tracking) | Quality scores, session-level slicing and model pricing tiers. | Bring existing traces and show exactly how a later result changes attributed value. |
| [LangSmith • Cost tracking](https://docs.langchain.com/langsmith/cost-tracking) | Supports automatic model costs and manually submitted tool and retrieval costs. | Exclude duplicate charges when a gateway and a model trace report the same call. |
| [Intercom • Fin reporting](https://www.intercom.com/help/en/articles/7837533-fin-ai-agent-reporting) | Distinguishes customer-confirmed and assumed resolution. | Compare both with an independent business record 7 days later. |
| [Retell • Get Call](https://docs.retellai.com/api-references/get-call) and [Vapi • Scorecards](https://docs.vapi.ai/observability/scorecard-quickstart) | Retell exposes analysis and call costs. Vapi can score structured outputs. | Price a transfer leg, human wrap-up and a subsequent chat once. |
| [Decagon • Experiment Hub](https://webflow2.decagon.ai/blog/experiment-hub) | Describes conversational experiments with quality, cost and outcome metrics. | Compare net value across follow-up contacts beyond the initial conversation. |
| [LLM-CostOps • Project README](https://github.com/LLM-Dev-Ops/cost-ops) | The repository advertises multi-provider costs and ROI attribution. | Audit its actual code, maintenance, licensing, test coverage and reproducibility before reuse. |
| [OpenMeter • Metering](https://openmeter.io/docs/metering/guides/best-practices) and [OpenCost • Allocation](https://opencost.io/docs/specification/) | Usage event deduplication and Kubernetes resource costing respectively. | Use as inputs and reconcile to invoices before trusting totals. |

**Competitive conclusion.** Cost per trace, assigned dollar values, dashboards, effective dates, evidence grades and experiments already have precedents. The testable advantage is how quickly an independent team can produce a reconciled result spanning several systems, preserve corrections and add another domain. The strongest substitute may be a customer's existing warehouse, SQL and a spreadsheet. Include it in every comparison.

## 03 · A transaction that proves the product works

A shopper requests a refund of $40. The chatbot promises success without a settled payment. A voice agent repeats a question without progress. A human fixes the request. The processor later confirms settlement. Shopify explicitly distinguishes creation of a refund from movement of funds. See [Shopify • Refund creation](https://shopify.dev/docs/api/webhooks/2026-01) and [Shopify • Refund processing](https://shopify.dev/docs/api/admin-graphql/latest/objects/Refund).

| Step | Evidence and outcome | Handling cost | Separate economic effect |
|---|---|---:|---:|
| Chat | Explicit success claim contradicted by a definitive payment failure. Wrong. | $0.18 | $3.00 observed goodwill credit for the wrong promise |
| Voice | Repeated request, unchanged state, transfer. Looped. | $0.42 | $1.00 assumed friction cost in the scenario only |
| Human | Four active minutes at $24 per hour, plus a successful settlement. Success. | $1.60 | $6.00 modelled one-time value of a correctly closed case |
| Shared service | $0.30 allocated to the human transaction for this example | $0.30 | None |

**Three mutually exclusive readings.** Total handling cost is $2.50. The $40 principal is excluded from the support efficiency comparison because it was owed in either workflow. A merchandise margin analysis would account for it separately. Never add the $6 as avoided handling time if that same labour benefit is already credited elsewhere.

- Observed costs and losses amount to $5.50 including the credit. The full benefit is unknown, so observed ROI stays unavailable.
- With a signed-off $6 closure value and $3 loss, the model gives $0.50 net and 20% return on handling cost.
- Add the hypothetical $1 friction loss and net falls to −$0.50, or −20%. That single judgement changes the decision. Show this sensitivity prominently.

| Transaction | Cost | Benefit | Loss in scenario | Net | Return on handling cost |
|---|---:|---:|---:|---:|---:|
| Chat | $0.18 | $0 | $3 | −$3.18 | −1766.67% |
| Voice | $0.42 | $0 | $1 | −$1.42 | −338.10% |
| Human including shared service | $1.90 | $6 | $0 | $4.10 | 215.79% |
| Journey | $2.50 | $6 | $4 | −$0.50 | −20% |

The percentages on cheap failures are extreme. Sort the work queue by total money at risk and evidence quality. Never rank employees by these figures. The final team received closure credit by convention. That does not establish causation or comparative staff performance.

**Challenge the demo.** Send the settlement twice, then deliver a reversal two days late. Duplicate delivery must add nothing. The reversal removes the $6 once under this policy. Scenario net becomes −$6.50 with unchanged costs. Preserve the original report and show the adjustment separately. If the reversal was due to a subsequent customer action, record its reason before changing the historical correctness label.

## 04 · Measurement contract

### Define the unit before counting

A journey represents one business objective. A transaction is one evaluable attempt at a defined task with a terminal condition. A chat turn, GPU call or database read is usually a lower-level event. Retries stay inside an attempt unless the policy declares a new attempt. A transfer may end one transaction while the journey remains open. Keep both labels. A successful rescue must not erase the initial failure.

A single contact may contain several intents. Use an explicit intent or task ID where available. Divide shared contact costs by active segments or an approved rule. If evidence is insufficient, leave the split unresolved. An order with three items, two tickets and one refund is a graph. Use typed links like concerns, pays, corrects and supersedes, following the relationship model in [OCEL 2.0 • Relationships](https://www.ocel-standard.org/). A relation enables navigation. A separate ownership record determines who receives financial credit.

### Three questions, three metrics

| Question | Calculation | Rule |
|---|---|---|
| How expensive is a correct result? | Total handling cost of all eligible attempts ÷ distinct correctly completed objectives | Report unresolved and failed work in the numerator. If nothing succeeds, show cost and no ratio. |
| What economic value is assigned to this transaction? | Net = benefit − loss − handling cost. ROI = 100 × net ÷ handling cost | Display the value basis, evidence coverage and denominator. A ratio below −100% is possible when extra losses occur. |
| Did changing the workflow help? | Mean net per eligible case in treatment minus the same mean in control | Report the uncertainty and implementation costs at the appropriate scope. A single case cannot reveal both possible outcomes. |

**Group returns.** Add signed net amounts and divide by the sum of costs within a common currency and scope. Never average transaction ROI percentages. A $1 case returning $1 net and a $99 case returning zero net produce 1% combined ROI. Keep a zero-cost row's value in the numerator for a complete group. Individual nonpositive denominators produce a null ratio with a reason. Missing cost is different from measured zero.

**Incomplete coverage.** Every accepted transaction gets an evaluation record even when monetary results are unavailable. Report eligible counts, evaluated counts, costed counts, valued counts, unresolved counts and exclusions. Show a complete-case ratio explicitly labelled as such, plus the known cost of excluded rows. Suppress an all-population point estimate where material inputs are missing. Show ranges only when bounds have a defensible source.

### Separate sources of value

1. **Observed amounts** come from source records such as a posted credit or a contractual charge. A paid order can be observed while its attribution to an earlier chat remains uncertain.
2. **Modelled amounts** require a named owner, evidence period, method, uncertainty range, review date and exclusion rules. Example for a cart event, 8% conversion probability × $25 contribution margin gives $2 expected value. A control conversion rate of 6% would imply $0.50 incremental value only under a valid comparison. Keep these metrics separate.
3. **Scenario amounts** represent assumptions such as a $10 penalty for repetition. Keep them out of observed loss totals. An approved rule can still be an assumption.
4. **Incremental impact** comes from an experiment or a qualified observational comparison. Store the population, intervention, estimand and study ID separately. Do not label each participant's individual benefit as causally proven.

Record amount provenance and attribution strength in separate fields. An observed fee allocated by an approximate rule has a known amount and an estimated assignment. Store provisional estimates and replacement actuals under one economic key. Show either the estimate or the actual for that key at a given cutoff.

### Cost mechanics

| Cost driver | Calculation and source | Protection against overstatement |
|---|---|---|
| LLM and tool requests | Sum uncached input, cache read/write, output and other independently priced units at the effective contract rates. Apply minimums and volume tiers at contract scope. | Prefer an authoritative charge ID. Mark retry usage separately. A provider total replaces its component estimate. |
| Voice | Use billed seconds, rounding increment, connection fees, transfer legs, transcription and synthesis, observing the contract. | When an all-inclusive total exists, treat component rows as explanation. Validate whether amounts are cents or currency units before ingestion. |
| Compute and storage | Allocate the service-period pool by measured CPU seconds, memory GB-seconds, GPU seconds or request bytes. Model CPU and memory as separate pools or budgeted shares. | Exclude direct charges already captured. Leave idle or unexplained consumption visible. |
| Human | Approved fully loaded role cost for the period ÷ practical productive seconds × attributed active seconds. Retain original measured time and approved adjustments. | Exclude queue wait and passive windows. Split concurrent sessions. Use role-level aggregates in normal views. |
| Shared tools and overhead | Direct, then measured allocation, then an explicit fallback. Report marginal and fully loaded views. | Keep unused licences, idle capacity and unassigned costs visible. Reconcile to the same period and basis. |
| Measurement overhead | Meter evaluator inference, review minutes, ingestion, retention and compute separately. | Include them once in product adoption economics. Never recursively evaluate the evaluator. |

The human costing approach draws on [Time-driven costing study](https://pubmed.ncbi.nlm.nih.gov/25363431/). For cost data, use [FOCUS • Effective Cost](https://focus.finops.org/docs/specification/v1-4/columns/cost-and-usage/effective-cost/) for economic period costs and a separate invoice view for cash billing. [OpenCost • Allocation](https://opencost.io/docs/specification/) supplies allocation inputs. [FinOps Foundation • Unit costs](https://www.finops.org/pro/unit-economics-playbook-calculate-the-unit-cost/) provides the wider unit-cost context.

**Examples to implement as invariants**

- A $100 pool contains $10 idle, $5 unassigned and $85 distributable. Workloads with weights 2 and 3 receive $34 and $51. If all weights are zero, keep all $85 unassigned. A provider bill and the resource allocation of the bill represent one pool.
- A worker handles A for minutes 0–6 and B for 4–10. Equal sharing during the overlap gives 5 minutes each, or $2 each at $24/hour. Two distinct workers can legitimately contribute simultaneous time. Use the union of intervals per worker before splitting.
- Each charge has exactly one economic identity per tenant and scope. Allocation shares sum to one including any residual. For a $0.01 split across three recipients use deterministic largest-remainder rounding with a stable tie-breaker. Preserve higher precision until settlement.
- Store decimal amounts and unit codes. For multi-currency portfolios retain source amount, currency, FX source, timestamp and reporting currency. Reject cross-currency totals without approved rates. Reject NaN, infinity and negative quantities where credits should be explicit reversals.

### Aggregation contract

Give each transaction one primary channel and accountable team as of the event. Separately report involved channels, work contributors and attributed shares. Journey outcomes are counted once under an explicit reporting basis such as origin channel. Show either allocated additive totals or clearly labelled non-additive participation counts. Default to closure cohorts for quality comparisons, posting-date views for reconciliation and event-time views for monitoring. Save timezone, policy set, reporting basis and cutoff in every export.

## 05 · How outcomes are decided

**Two fields prevent forced answers.** Store lifecycle state independently from outcome. States include open, waiting, provisional, final, disputed and adjusted. The terminal label set defaults to success, wrong, looped, errored and no_answer. Until the evidence is adequate, the outcome can be null with a required reason and owner. An unknown result must never silently become an unanswered request.

| Label | Evidence required in the reference policy | Counterexample |
|---|---|---|
| Success | Intended target, amount and destination match the independently confirmed end state within the required window. | An HTTP 200 only acknowledges receipt. |
| Wrong | A supplied answer or committed action contradicts an authoritative record, approved rubric or adjudication. | A pending settlement alone cannot contradict a promise of future processing. |
| Looped | Repeated intent and requested information with unchanged relevant state, no progress and no approved repeat reason. | Two legally required identity checks or new information. |
| Errored | Terminal system failure with no recovery inside the transaction. | A timed-out call followed by a successful retry. |
| No answer | Response deadline plus lateness allowance elapsed, coverage is healthy, an answer was expected and none arrived. | Missing transcript, intentional refusal or user cancellation. |

### Ordered decision path

1. Check identity, source health, deadlines and required fields. Quarantine conflicting final records and ambiguous joins. If there is a reliable answer but its correctness is unknown, queue it for review.
2. Match the requested target against business state. For chat use structured tool receipts, authoritative policy versions and outcome webhooks. A verified wrong commitment outranks a success claim. A verified correct completion can retain a recovered-loop flag.
3. Apply the configured terminal precedence. One example is proven wrong, verified success, unrecovered error, terminal loop, then no answer. Record all matched rule IDs, secondary flags and the chosen explanation. Domain owners decide ties in fixtures before publication.
4. For text-only tasks, start with exact structured checks and approved reference answers. Add semantic retrieval for paraphrases, then a calibrated classifier. Use an isolated LLM judge only for ambiguous cases where it improves reviewed results. Extract a label, reason code and evidence IDs. Never let a model set a price.
5. Review high-value conflicts and sample accepted decisions randomly. Store independent decisions and reviewer disagreement. Separate operational review from model training labels. Re-run only affected evaluations after adjudication.

### A defensible loop detector

Group turns by task and actor. Strip boilerplate and sensitive fields. Track a state fingerprint from intent, required fields, fields already supplied, backend status and action results. Compare the current request against the previous five relevant turns. Start with three equivalent requests without progress as a candidate. Suppress expected verification, deliberate retries with changed state, speech recognition repairs and new intents.

Benchmark literal matching, embedding similarity with no-progress checks, then a supervised model using repetition count, time gap, intent, state change, tool-result hash and customer corrections. Select thresholds on held-out tenants and languages. Show the repeated spans and missing progress. Preserve flags for loops resolved within a successful transaction. A valid transfer is a routing event.

### Model policy and review economics

Use a stratified sample with two independent reviewers and arbitration. Include English, Hindi and code-switched conversations if targeting Indian support teams. Build a hard set for sarcasm, incorrect amounts, silence, partial transcripts, successful retries and contradictory confirmations. Keep a random traffic sample to estimate prevalence. Split by journey, tenant and time before tuning. Never use information unavailable at the prediction cutoff for live predictions.

Prefer a cheaper method if uncertainty intervals overlap and high-loss recall is preserved. Estimate review priority as expected reduction in decision error minus review cost. Mandatory policy reviews override ranking. Calibrate probabilities using held-out data. Report error at several coverage levels. An LLM's stated confidence does not qualify as a calibrated probability. See [Yao et al. • τ-bench](https://arxiv.org/abs/2406.12045) for database-state evaluation and [Zheng et al. • Judge bias](https://arxiv.org/abs/2306.05685) for judge limitations.

## 06 · Versioned configuration across industries

### One core, different evidence

| Pack | Transaction boundary | Completion proof | Cost drivers | Loss or value evidence |
|---|---|---|---|---|
| E-commerce | Cart amendment request to cart mutation | Correct product, variant, quantity and cart | Service requests, inventory lookup, assistance | Modelled contribution until replaced by attributable order value |
| Insurance | Administrative claim intake to acknowledgement | Required documents linked to correct case, acceptance receipt | Document pages, review seconds, external checks | Measured rework or distinct contractual fee. Exclude legitimate claim payouts from handling losses. |
| Hospital administration | Appointment request to booking | Scheduling system confirms requested slot and service | Staff, reminders, scheduling interface | Approved administrative rebooking cost. Avoid speculative clinical valuations. |
| Supply chain | Dispatch instruction to verified handoff | Correct item, destination and handoff record | Scans, API, operator effort, handling | Actual rerouting cost or service credit, checking for overlap |
| Chat support | One support intent to answer, escalation or deadline | Authoritative answer, tool state or reviewer | Model calls, tools, agent time | Observed credits and explicit assumptions for friction |
| Voice | Call task to verified completion or transfer | Call record linked to booking, payment or disposition | Billed legs, speech services, wrap-up | Actual callback expense or separately modelled abandonment |
| Professional services | Deliverable request to accepted revision | Approval tied to required version and scope | Professional time, review, third-party fees | Attributable fee or agreed service credit |

Channel and industry are independent dimensions. A hospital may use voice for booking. Compose a base policy, industry settings, task policy, channel-specific evidence rules and approved tenant overrides. Compile a single immutable effective policy per applicable scope. Reject incompatible settings. No runtime lookup of whichever draft is newest.

### What belongs in a policy release

- Identity, lineage, applicable scope, effective interval, event-time anchor, schema revision and content hash.
- Event mappings and aliases, object keys, allowed links, start/end criteria, dedupe identifiers, required sources and missing-data behaviour.
- Taxonomy, label mapping, secondary flags, ordered predicates, business calendars, deadlines, lateness window, reviewer route and test cases.
- Unit registry, rate card references, precision, shared pool drivers, economic keys, overlap exclusions, FX method, value evidence and bounds.
- Reviewer, author, expiry date, rationale, approvals, model and prompt identifiers, calibration version and rollback target.

Prefer a form-backed JSON document with validated YAML import and JSON Schema. Start with a small set of typed predicates such as equals, contains, threshold, duration, state transition, frequency and existence. Keep all monetary operations in a fixed decimal library. Introduce [CEL • Language](https://cel.dev/) for more expressive boolean predicates only after conformance testing and evaluation budgets. Evaluate [OPA • Configuration](https://www.openpolicyagent.org/docs/configuration) for central authorization if policy administration grows. Never execute uploaded scripts, arbitrary SQL, templates or remote lookups in the decision path.

### Release lifecycle

Draft → validate → run fixtures → compare on a historical snapshot → finance and operations approval → schedule → canary → publish → supersede. Require nonoverlapping effective windows within the same compiled scope. A workflow pins its outcome policy at start. Costs use rates effective at consumption time. Contract settlement rules can use a separate, explicitly recorded date. Simulate backdated changes in an isolated scenario. A rollback publishes a new release with earlier content.

For each run, save the event set digest, original evaluation cutoff, price and allocation snapshot, policy hash, evaluator build, model outputs, data quality state and rounding rules. A replay reuses recorded model decisions. Calling a model again is a new evaluation. Expose **as originally reported**, **latest corrected** and **scenario** views. Deltas must reconcile between them.

**Boundary of configuration.** Adding a task with known evidence and existing operators should require no deployment. A new proprietary source, novel signal extraction method or new kind of contractual formula may need a reviewed adapter or generic operator. Keep all customer-specific rules in the policy. Block release if a pack requires a customer-name branch in the core.

## 07 · Ingestion and data architecture

### Reference flow

~~~text
Support system    Order / payment     Human work logs     AI / cloud
      |                 |                    |                  |
      +-----------------+--------------------+------------------+
                        |
           Signed events or read-only batch
                        |
           Validate, redact, store, acknowledge
                        |
         Deduplicate and link tasks to evidence
                   /                   \
       Classify outcome          Price and allocate usage
                   \                   /
              Apply versioned value rules
                        |
          Append entries and correction records
                        |
       Reconcile sources, publish read models
                 /           |             \
           Case review     Finance      API and alerts
~~~

**Two ingestion paths.** Use complete business events for counts and a link to diagnostic traces for details. [OpenTelemetry • Sampling](https://opentelemetry.io/docs/concepts/sampling/) explains why sampled traces cannot establish a population total. Carry trace IDs across services and preserve direct usage receipts separately. [OpenTelemetry • GenAI](https://opentelemetry.io/blog/2026/genai-observability/) describes evolving GenAI usage attributes. Pin adapter mappings and test upgrades. Use [CloudEvents • Event contract](https://github.com/cloudevents/spec/blob/main/cloudevents/spec.md?plain=1) for the event envelope and [OCEL 2.0 • Relationships](https://www.ocel-standard.org/) for object relationships.

### First integrations in delivery order

1. Import a CSV or JSONL export of transactions, authoritative results, rates and work intervals. Provide a mapping wizard, preview, duplicate report, unlinked sample and source totals. Deliver the first useful review without installing an SDK.
2. Add Zendesk ticket history and explicit time tracking fields via read-only integration. [Zendesk • Ticket metric events](https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_metric_events/) provides metric events. [Zendesk • Time tracking](https://support.zendesk.com/hc/en-us/articles/4408828227098-Setting-up-the-Time-Tracking-app?page=1) documents time tracking. Validate that the field was enabled and distinguish last-update time from cumulative time. Never price a ticket's entire open duration as labour.
3. Add Shopify refunds and linked payment status. Keep a pending state until external confirmation. Reconcile by incremental backfill. Detect repeated refunds on the same order by refund and transaction identifiers, not solely the order ID.
4. Add a Python SDK and OpenTelemetry adapter for usage and links. Accept Langfuse or LangSmith trace IDs so customers can preserve their tooling. Add Retell only when a pilot has voice traffic. Require separate identifiers for transfers and verify the provider's reported units against one statement.
5. Import contract billing files, [FOCUS • Effective Cost](https://focus.finops.org/docs/specification/v1-4/columns/cost-and-usage/effective-cost/) data and optional [OpenCost • Allocation](https://opencost.io/docs/specification/) resource weights. Prefer file-based integration until real-time economics are needed. Later add a TypeScript SDK and warehouse source templates based on paid demand.

### Minimal event for the production design

~~~json
{
  "specversion": "1.0",
  "id": "settlement-901",
  "source": "urn:pilot:processor",
  "type": "payment.refund.settled",
  "time": "2026-12-15T09:07:00Z",
  "subject": "refund/rf_21",
  "datacontenttype": "application/json",
  "data": {
    "journey_id": "j_17",
    "transaction_id": "tx_3",
    "amount": "40.00",
    "currency": "USD",
    "payment_ref": "p_901",
    "order_ref": "o_881",
    "schema_version": 1
  }
}
~~~

Derive tenant and accepted sources from credentials. Add received time, sequence if provided, policy-independent normalization version, trust tier and payload digest server-side. The amount is the refunded principal. Its mere presence does not create benefit.

### Delivery and identity invariants

- Authenticate, validate signature and replay window for each vendor, apply per-tenant quotas, validate schema, then persist the normalized event and outbox job in one database transaction before returning success. See [Stripe • Webhook delivery](https://docs.stripe.com/webhooks). A failed write must never receive a success acknowledgement.
- Enforce uniqueness on tenant, source and event ID. Same payload returns the prior receipt. Same identity with a different normalized digest creates a conflict. For different event IDs describing the same economic event, enforce a second key such as processor, charge ID, cost component and revision.
- Prefer explicit business IDs. Use a verified bridge table for schema differences. Time and customer similarity are candidate links only. Do not auto-merge records that would move money on weak evidence. Two identifiers may legitimately describe separate attempts at the same intent.
- Use source progress markers, sequence and business time to order records. A scheduled timeout produces no_answer only after a source completeness check. Late evidence reopens the affected scope. Late pooled costs trigger recomputation for the entire impacted pool.
- Keep an outbox lease, bounded retries with jitter, quarantine with reason and a safe replay command. Partition work per journey or use optimistic revision checks. Discard stale job results. Replaying a batch must converge to the same ledger projection with no additional financial effect.

### Logical storage model

All tables use tenant-scoped identifiers and tenant-aware foreign keys. Store UTC timestamps plus the original business timezone and both event and recording dates where needed.

| Table group | Essential fields | Main invariant |
|---|---|---|
| sources, import_runs, cursors | owner, permitted scopes, checksum, expected total, received count, watermark | Coverage and freshness are visible per source |
| events, event_objects, object_links | source, event ID, digest, subject, object, relation, confidence | Unique source ID and traceable links |
| journeys, transactions, attempts | type, start, close, primary dimensions, parent, pinned version | Stable boundaries and distinct counting |
| work_intervals, usage_facts | resource pseudonym, quantity, unit, range, external charge ID | Deduplicated work and metering |
| policies, rate_cards, releases | digest, scope, valid interval, system time, signatures | Reproducible historical interpretation |
| outcome_decisions, reviews | label, flags, evidence IDs, reviewer, model snapshot, reason | Every decision can be explained |
| cost_pools, allocation_lines | source amount, basis, period, driver, weight, residual | All assigned and residual amounts equal source |
| economic_events, postings | economic key, benefit/loss/cost, signed amount, scope, revision, reversal link | One active economic amount per key and view |
| reports, snapshots, experiments | filters, cutoff, cohort, manifest, totals, variant | Published numbers remain reproducible |

Use a signed analytical subledger. Increases in costs and losses are negative and benefits positive. A correction posts an inverse amount referencing the earlier entry, then a replacement if necessary. Store cost type separately so denominator corrections work. Never sum both original and replacement without the reversal. Keep scenario records outside the booked view. This product is a management reporting system. Official accounting stays in the customer's finance system.

### API surface

| Operation | Behaviour |
|---|---|
| POST /v1/events:batch | Idempotent array with accepted, duplicate, conflict and rejected receipts per item |
| POST /v1/imports and GET /v1/imports/{id} | Dry run, mappings, counts, errors and resume cursor |
| GET /v1/transactions/{id}/explain | Timeline, decision path, amounts, evidence links, exclusions and revisions |
| GET /v1/journeys/{id} | Attempt graph, attribution shares and deduplicated totals |
| POST /v1/policies/validate and /simulate | Structural validation and scenario deltas without writes to official projections |
| POST /v1/releases | Signed approval and effective window with optimistic concurrency |
| POST /v1/reviews/{id}/decisions | Reason-coded judgement with independent approval where required |
| GET /v1/metrics | Allowlisted groups, currency, basis, cohort, coverage, cutoff and cursor |
| POST /v1/reconciliations and /v1/exports | Asynchronous signed result with snapshot digest and expiry |

All responses include request ID and schema version. Amounts are decimal strings. Restrict group cardinality, pagination and export access. Return distinct errors for unsupported units, invalid policy intervals, incomplete sources and ambiguous links. Contract tests must cover retries and tenant isolation.

## 08 · Technology and operating model

**Use a modular monolith with a separate worker process.** This fits a small Python team. Keep the evaluator a pure function over explicit snapshots. Money, identity, evidence and reporting need strong consistency. Start with a single database and instrument bottlenecks before introducing distributed services.

| Layer | First choice | When to change |
|---|---|---|
| API and contracts | Python, FastAPI, Pydantic, SQLAlchemy, Alembic, OpenAPI | Provide generated clients after the API survives two integrations |
| Policy and arithmetic | JSON Schema, typed predicates, Python Decimal, PostgreSQL NUMERIC | Add CEL for restricted predicates after cross-runtime golden tests. See [PostgreSQL • Numeric types](https://www.postgresql.org/docs/current/datatype-numeric.html). |
| Persistence | Managed PostgreSQL, tenant-aware indexes, encrypted object storage for approved batches | Partition event tables when retention and query plans demand it |
| Work queue | PostgreSQL jobs with leases, outbox and SKIP LOCKED restricted to workers. See [PostgreSQL • Queue semantics](https://www.postgresql.org/docs/current/sql-select.html). | Adopt a durable workflow service such as [Temporal • Durable execution](https://docs.temporal.io/durable-execution) if multi-day approvals and cancellation logic dominate engineering time. |
| Analysis | SQL summaries, Parquet export, local [DuckDB • Parquet](https://duckdb.org/docs/data/parquet) for repeatable offline runs | Add ClickHouse as a rebuildable read model when dashboards miss measured targets despite profiling and preaggregation |
| Product UI | React, TypeScript, accessible table and chart components, server-side filtering | Use streaming notifications only for time-critical review queues |
| Models | Rules first, then scikit-learn baselines, sentence embeddings, calibrated classifiers and an optional structured-output judge | Fine-tune only when high-impact failures persist on blinded tests |
| Reliability | OpenTelemetry, Prometheus-compatible metrics, structured redacted logs, daily restore checks on test data | Move to a broker when multiple independent consumers need replay or measured backlog exceeds the worker design |
| Delivery | Docker Compose for development, managed containers, managed secrets, migration checks, test/staging/production separation | Add private deployment and region isolation for contracted requirements |

**Reuse where it helps.** Integrate OpenCost for Kubernetes attribution, OpenMeter for existing usage streams, and existing AI tracing tools. Keep transaction boundaries, outcome evidence, economic ownership, correction semantics and policy replay under product control. Evaluate process-mining libraries in research before embedding. [PM4Py • Licensing](https://processintelligence.solutions/pm4py/) describes licensing choices to review. A public repository is not evidence of fitness for production.

### Production controls

- Minimize data at the source. Default to opaque references, structured facts and redacted excerpts. Exclude raw audio, full medical notes, payment credentials and model secrets. Use [OpenTelemetry • Sensitive data](https://opentelemetry.io/docs/security/handling-sensitive-data/) for collector filtering. Never forward raw transcripts to a third-party model by default.
- Apply scoped service credentials, tenant-aware authorization, least privilege and database row policies. Runtime accounts must not be owners or have bypass privileges. Test background workers, exports, backups, caches and object URLs for isolation. See [PostgreSQL • Row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html).
- Roles include integrator, reviewer, policy author, finance approver and auditor. Require a second person to publish monetary changes. Mask staff rates and identifiers. Record access and export events. Avoid employee surveillance and individual performance ranking.
- Treat transcript and uploaded content as untrusted. Judges receive no tools or credentials, an allowlist of evidence IDs and validated output schemas. Reject fabricated references. See [OWASP • Prompt injection](https://genai.owasp.org/glossary/prompt-injection/). A model cannot publish policies, change ledger entries or execute refunds.
- Maintain retention tiers and a deletion path for identifying evidence. Separate purgeable evidence from non-identifying totals. After erasure, expose replay limitations. Keep a signed manifest for each report. A digest helps detect tampering but cannot prove source accuracy.
- Use synthetic records for healthcare and insurance demos. Before real deployments, confirm contracts, processing roles, jurisdiction, retention, staff monitoring rules and any required privacy assessments with the customer. No compliance certification is assumed.
- For outages, hold uncertain evaluations, restore from a known snapshot, replay new events and reconcile before reopening exports. Test a missing source, rate leak, corrupt mapping, model outage and tenant access incident. Assign a named incident owner and record recovery steps.

### Capacity and cost planning

Illustrative workload for sizing only. At 100,000 transactions daily, 12 events each and 1.5 kB per normalized event, plan for 1.2 million events per day, about 14 per second on average, 278 per second at a 20× peak and 54 GB of raw events over 30 days. Measure actual indexes, WAL, copies, backups and report storage separately. Benchmark realistically skewed tenants and retries.

If 5% require a judge, budget 5,000 calls daily. At an assumed $0.002 per call that is $10 daily. If 0.5% need 3 minutes of review at $24 per hour, review consumes 25 staff-hours and $600 daily. This is a warning about operating capacity. Prioritize economically material reviews, maintain a random audit sample and keep unresolved results visible. Cap each tenant's evaluation spend and alert when confidence coverage falls.

Model monthly delivery cost as infrastructure + retention + inference + review labour + support + connector maintenance. For target gross margin g, a starting price floor is delivery cost divided by (1 − g). At a hypothetical $300 monthly cost and 70% target margin the floor is $1,000. Verify that customer value and alternatives support that price. If they do not, reduce delivery cost or change the offer.

## 09 · Product experience

| Screen | What must be visible | Action |
|---|---|---|
| Connect and verify | Required columns, example records, join coverage, mismatched currencies and time field warnings | Preview a redacted import, correct mappings, approve first run |
| Operations overview | Net by evidence basis, cost per successful objective, reconciliation gap, pending count and source freshness | Filter by time, channel, journey, team, transaction type and release |
| Loss investigation | High-loss categories, volume, loss per case, confidence and representative exceptions | Assign an owner and create a proposed fix |
| Transaction receipt | Intent, outcome proof, timeline, raw quantity × rate, allocation, reason codes, policy revision, linked correction | Challenge a label, open a trace or export a redacted receipt |
| Review queue | Conflict, exposure, deadline, reason and relevant references | Adjudicate, request evidence or defer |
| Policy studio | Draft diff, affected population, old/new totals, failures and distribution by channel | Test, request approval, schedule or roll back |
| Finance close | Direct, allocated, idle, unassigned and excluded sums, with source and period | Resolve discrepancies and publish a snapshot |
| Experiment report | Eligible population, assignment, uncertainty, guardrails and net effect | Record decision and link to release |

Start the dashboard with an evidence-basis selector. Put cost and unresolved volume beside ROI. Avoid combining an assumed loss with observed revenue in a single unlabeled number. If a source stops reporting, replace the green success indicator with a freshness warning. Include a downloadable, accessible tabular alternative for every chart.

**First pilot demo.** Import the refund journey, click the incorrect chat answer, open the processor failure, verify the labour calculation, switch off assumed friction, show the sign change, post the late correction and reproduce the previous report. Finally load a professional-services approval workflow with no chat events. A second reviewer should be able to repeat this without the founder.

## 10 · How to establish an advantage

### Benchmark the whole product

Publish a versioned, synthetic test set with expected outcomes and independent arithmetic. Add permissioned, de-identified real cases for external validation. Avoid redistributing customer records. [4TU • BPI Challenge](https://community.data.4tu.nl/2019/11/22/bpi-challenge-making-available-data-from-industry-and-organizations-to-advance-in-the-field-of-process-analytics/) offers historical process-log references for testing sequence reconstruction. Real logs without outcome and cost labels cannot establish monetary accuracy. Adapt the end-state verification idea from [Yao et al. • τ-bench](https://arxiv.org/abs/2406.12045) separately for conversational tasks.

| Test track | Baseline | Acceptance criterion for the pilot |
|---|---|---|
| Accounting correctness | Independent SQL or spreadsheet keyed by source charge | Exact agreement on golden ledgers after rounding. No duplicate credits under retry, restart or event reordering. |
| Reconciliation | Finance-approved source totals | Every source amount accounted for, including residuals. Target at least 95% of eligible cost assigned by supported drivers. Report marginal and shared coverage separately. |
| Linkage | Exact IDs and hand-checked pairs | At least 99% precision for automated links on adjudicated sample, plus coverage. Require manual handling of ambiguous high-impact links. |
| Outcome accuracy | Ticket status, rules only, text-only judge, hybrid | Target macro-F1 ≥0.85 and wrong-outcome recall ≥0.90 on a held-out pilot set. Publish per-class confidence bounds, abstentions and coverage. |
| Financial error | Flat outcome values and uniform cost per contact | Target 20% lower mean absolute net error against independently priced cases than the strongest available baseline, with paired uncertainty. |
| Change control | Manual SQL update and spreadsheet rerun | Original export reproducible to the smallest currency unit. Scenario changes do not alter published reports. |
| Adoption | Customer's existing workflow, vendor trials where available | Measure time from clean file to first explained case. Target under 30 minutes and a second configured workflow in one day. Report integration prep separately. |
| Operations | Replay at measured customer peak | Initial targets of p95 acknowledgement under 300 ms for small batches, provisional calculation within 60 s of sufficient facts, overview under 2 s on agreed load. |

These are proposed gates. None has been measured. Measure hardware, region, batch size, data mix, sample size, setup time, manual cleanup and implementation effort. A vendor feature without trial access stays untested. A fair comparison gives every system the same source data, implementation window and chance to use documented configuration. Report which measures each tool is designed to support.

### Dataset and evaluation protocol

- Start with 200 adjudicated pilot cases for discovery. Grow toward 1,000 or more examples across channels. Oversample rare costly errors and retain weights for population estimates. Use a separate unbiased sample. Report rare classes as inconclusive if intervals are too wide.
- Hold out later periods and one customer where possible. Freeze rate policies, label rubrics and evaluation code before the final test. Keep all retries and related cases on the same side of a split. For a new domain, show zero-configuration and configured results separately.
- Measure macro-F1, each class's precision and recall, abstention rate, labelled coverage, calibration, signed financial bias, mean absolute error and tail errors. Cluster bootstrap by customer or journey as appropriate. Include financial error on unresolved cases as a separate bound. Avoid relative percentage errors around zero.
- Run ablations for independent outcome evidence, state-aware loops, shared cost drivers, late corrections and semantic judging. Track incremental correctness, added cost and latency. Compare loss-ranking usefulness by asking operators to independently review the top 20 flagged cases.
- Run adversarial fixtures for partial refunds, multiple customer intents, duplicated event IDs, silent source outage, late rate change, transferred calls, overlapping work, missing amounts, prompt injection, same ID across tenants, a 23-hour day and two currencies. Require deterministic replays and tenant separation before a pilot.

### Show a workflow improvement

For the first controlled trial, assign eligible customers to current routing or an earlier human handoff at the first qualifying loop. Keep returning customers in the same arm. Define the trigger and exclusions before assignment. Do not expose unsafe alternatives. Account for queue spillovers and consider randomizing whole queue-time blocks if staff capacity is shared.

Predefine net per eligible case over seven days, wrong-action rate, repeat contact, wait time, staff overload and customer complaints. Estimate baseline variance and choose a minimum meaningful effect before computing sample size. As an illustration, with independent observations, standard deviation $5, a $0.50 difference, two-sided 5% significance and 80% power, a normal approximation gives about 1,568 per arm. Increase for clustering, attrition or sequential monitoring. Do not treat this as a universal target.

Analyze by original assignment, check assignment imbalance per [Microsoft Research • Sample ratio mismatch](https://www.microsoft.com/en-us/research/publication/diagnosing-sample-ratio-mismatch-in-online-controlled-experiments-a-taxonomy-and-rules-of-thumb-for-practitioners/?lang=zh-cn) and wait for equivalent maturity. Report the difference and interval alongside outcome quality and costs. If the variant saves $0.40 per eligible case at 50,000 cases monthly, the estimated monthly effect is $20,000 before uncounted fixed costs. This is illustrative. Historical repricing changes assumptions. It cannot tell us how a person would have responded to a different conversation.

## 11 · Delivery plan and commercial test

Assume one experienced full-time engineer with access to an operations reviewer and a finance partner for a few hours per week. These are effort estimates for a read-only pilot. Access approvals, deployment reviews and poor-quality data can dominate elapsed time. With two engineers, separate data integration from evaluation and user experience after the contract is stable.

| Window | Deliverables | Exit test and dependency |
|---|---|---|
| Weeks 1–2 | Interviews, field inventory, independent manual baseline, 20 golden journeys, configuration format, data handling plan | Sponsor accepts the unit of work, source of truth and double-count exclusions. If no data access, continue with synthetic data and mark adoption unproven. |
| Weeks 3–4 | File importer, event validation, typed links, deterministic outcomes and decimal cost entries | Reconstruct the worked example and explain every number. Prove duplicate safety and second-domain portability. |
| Weeks 5–6 | Version registry, effective prices, work intervals, pool allocation, ledger adjustments, original and corrected views | Reprice a historical period without mutating its original report. Reconcile source totals to cents. |
| Weeks 7–8 | Read-only API, transaction receipt, filters, finance export and review queue | Independent analyst resolves a disputed case and completes an import without developer assistance. |
| Weeks 9–10 | Live support connector plus settlement source, replay recovery, redaction and source health | Dual-run against manual sample, recover missed webhooks and prove isolation. Narrow to batch if integration access is delayed. |
| Weeks 11–12 | Semantic loop candidate, optional judge, model comparison, blinded review | Enable only components that beat simpler rules on reviewed errors and cost. |
| Weeks 13–14 | Shadow pilot, reconciliation, load tests, incident drills and pricing interviews | Named operations and finance owners approve a weekly report, or document exact failures and revise. |
| Weeks 15–16 | Second workflow, test of handoff policy where approved, repeat onboarding, product decision | Start controlled evaluation only with required approvals and adequate volume. An adequately powered result may take longer. |

### First ten working days

| Day | Owner and deliverable | Done when |
|---|---|---|
| 1 | Product and operations choose one queue | One-page contract states eligibility, journey boundary and intended decision |
| 2 | Engineering inventories sources | Sample fields, permissions, clocks, unit codes and join keys mapped |
| 3 | Finance defines economic keys | Every benefit, loss and cost has one owner and exclusion rule |
| 4 | Quality lead labels cases | Include a recovered loop, an unverified result and a genuinely wrong answer |
| 5 | Engineering builds an independent baseline | A reviewer reproduces the first journey using source evidence |
| 6 | Engineering writes the import contract | Duplicates, bad identifiers, decimals and missing fields produce explicit receipts |
| 7 | Engineering implements the first policy | Every default outcome and pending path has a passing fixture |
| 8 | Engineering implements cost and correction entries | Replayed settlement and reversal produce exactly the expected result |
| 9 | Operations configures the second task | Same evaluator handles a human-only approval without changing application code |
| 10 | Team reviews pilot feasibility | Decide go, change scope or stop using coverage, remaining access and buyer evidence |

### Packaging and distribution

**Free local evaluation.** Publish the schema, synthetic cases, a small deterministic evaluator and a transparent benchmark. Make it possible to verify math without uploading customer data. Keep the paid value in managed connectors, ongoing reconciliation, approvals, team workflows and reliable operations.

**Paid pilot.** Price a single read-only queue for four to six weeks with an explicit technical scope. Deliver a reconciled statement, disputes, a workflow recommendation and a measure of analyst time saved. Ask buyers to commit before building a custom connector. Avoid taking a percentage of assumed savings.

**Subscription.** Test a platform fee plus a band of distinct eligible transactions with clear overage caps. Exclude duplicate deliveries, retries, policy replays and reviewer actions from billing units. Give customers a downloadable usage statement. Offer isolated hosting, SSO, regional controls and longer retention after the need is validated.

**Go-to-market test.** Target support operations leaders at businesses with existing AI agents, significant escalations and access to outcome systems. Ask for a historical reconciliation exercise. Present one well-evidenced disagreement between a resolution metric and actual completion. Track lead-to-data-access time, pilot conversion, analyst hours per account, weekly actions taken, renewal intent and support burden.

### What would justify continued development?

At least two independent pilot teams should repeat the workflow using existing adapters, a finance reviewer should reconcile the report, and a buyer should agree to pay for continued use. If the main value is only one-off analysis, test a service offering. If error labels dominate disputes, prioritize independent evidence connectors. If all apparent returns disappear when hypothetical penalties are removed, disclose that and reassess the buyer problem.

## 12 · Risk register and handoff

| Risk | Early signal | Owner and response |
|---|---|---|
| Impressive figures rest on assumptions | Sign changes under plausible penalty values | Finance publishes ranges and separates scenarios |
| Missing business outcomes | High assumed resolution and low source coverage | Integration lead prioritizes final-state feeds and withholds unsupported ROI |
| Double counting | Allocations exceed invoice or credit appears twice | Ledger owner blocks close and reconciles economic keys |
| Configuration becomes custom engineering | New task requires code branches | Platform owner adds reusable operators only with cross-pack tests |
| Biased review | Only expensive cases receive labels | Quality lead maintains a random control sample |
| Human tracking damages trust | Agent-identifiable reports proliferate | Operations limits reporting to role-level costing and confirms usage terms |
| Low-margin customer | Review time or integrations exceed fee | Product owner caps scope and measures cost to serve |
| Unsafe automated actions | A model recommendation triggers a live business change | Security owner keeps integration read-only and decisions human-approved |
| Late correction changes a closed period | Refund, appeal or invoice arrives after export | Finance posts a dated adjustment and publishes a bridge to the prior report |

### Definition of a credible first release

- Every ingested transaction is traceable to an outcome or explicit unresolved reason. Missing inputs never default silently to zero.
- A reviewer can navigate from any total to case, evidence, rate, policy, owner and correction.
- Replays are idempotent. Published snapshots survive policy updates. Gross cost and its residual reconcile to source scope.
- A second use case works with configuration alone using existing operators. All seven packs have synthetic fixtures.
- Aggregate metrics use a common basis and retain quality denominators. Observation, assumptions and causal evidence remain distinct.
- Security and recovery tests pass before connecting production data. Every advantage claimed externally is tied to a dated benchmark with a stated limitation.

### Companion files

The companion kit contains the editable plan, a machine-readable source register, seven small JSON policy examples, a Python reference calculator, a three-step scenario and executable tests. It exercises the basic accounting semantics on pre-normalized facts. It omits live adapters, authentication, persistence, semantic inference, interval splitting, FX, shared-pool calculation and production configuration controls. Treat these omissions as implementation work, not hidden capabilities.

## 13 · Research notes

Sources are linked beside the decisions they informed. The register below supports follow-up research. Product descriptions establish public claims only. This review did not include paid tenant access, independent vendor testing, a complete prior-art search or hands-on licensing assessment. Research, open-source project descriptions and vendor guidance carry different evidentiary weight.

1. [FlowX.AI • ROI Hub](https://www.flowx.ai/platform/roi-hub)
2. [FlowX.AI • VERA paper](https://research.flowx.ai/papers/vera.pdf#page=4)
3. [SAS • Individual transaction profitability](https://documentation.sas.com/api/collections/prftmncdc/2.42/docsets/prftmngs/content/prftmngs.pdf?locale=en#page=7)
4. [IBM • Human and automation costs](https://www.ibm.com/docs/en/process-mining/2.2.0?topic=settings-role-costs)
5. [Microsoft • Case metrics & loops](https://learn.microsoft.com/en-us/power-automate/minit/case-overview-statistics)
6. [Celonis • Payment term app](https://docs.celonis.com/en/editing-views-for-the-object-centric-payment-term-checker-app.html)
7. [Dynatrace • Business Flow](https://docs.dynatrace.com/docs/observe/business-observability/business-flow)
8. [UiPath • Business ROI Queues](https://docs.uipath.com/insights/automation-suite/2024.10/user-guide/business-roi-queues)
9. [Microsoft • Copilot Studio savings](https://learn.microsoft.com/microsoft-copilot-studio/analytics-cost-savings)
10. [Oracle • Agent value](https://docs.oracle.com/en/cloud/saas/fusion-ai/26b/aiaas/view-the-measured-value-of-agents.html)
11. [CloudZero • Unit economics](https://docs.cloudzero.com/docs/unit-economics)
12. [Skan • Cost per successful task](https://www.skan.ai/blogs/process-metrics-for-ai-agents)
13. [Langfuse • Metrics](https://langfuse.com/docs/metrics/overview)
14. [Langfuse • Cost tracking](https://langfuse.com/docs/observability/features/token-and-cost-tracking)
15. [LangSmith • Cost tracking](https://docs.langchain.com/langsmith/cost-tracking)
16. [Intercom • Fin reporting](https://www.intercom.com/help/en/articles/7837533-fin-ai-agent-reporting)
17. [Retell • Get Call](https://docs.retellai.com/api-references/get-call)
18. [Vapi • Scorecards](https://docs.vapi.ai/observability/scorecard-quickstart)
19. [Decagon • Experiment Hub](https://webflow2.decagon.ai/blog/experiment-hub)
20. [LLM-CostOps • Project README](https://github.com/LLM-Dev-Ops/cost-ops)
21. [OpenMeter • Metering](https://openmeter.io/docs/metering/guides/best-practices)
22. [OpenCost • Allocation](https://opencost.io/docs/specification/)
23. [Shopify • Refund creation](https://shopify.dev/docs/api/webhooks/2026-01)
24. [Shopify • Refund processing](https://shopify.dev/docs/api/admin-graphql/latest/objects/Refund)
25. [OCEL 2.0 • Relationships](https://www.ocel-standard.org/)
26. [Time-driven costing study](https://pubmed.ncbi.nlm.nih.gov/25363431/)
27. [FOCUS • Effective Cost](https://focus.finops.org/docs/specification/v1-4/columns/cost-and-usage/effective-cost/)
28. [FinOps Foundation • Unit costs](https://www.finops.org/pro/unit-economics-playbook-calculate-the-unit-cost/)
29. [Yao et al. • τ-bench](https://arxiv.org/abs/2406.12045)
30. [Zheng et al. • Judge bias](https://arxiv.org/abs/2306.05685)
31. [CEL • Language](https://cel.dev/)
32. [OPA • Configuration](https://www.openpolicyagent.org/docs/configuration)
33. [OpenTelemetry • Sampling](https://opentelemetry.io/docs/concepts/sampling/)
34. [OpenTelemetry • GenAI](https://opentelemetry.io/blog/2026/genai-observability/)
35. [CloudEvents • Event contract](https://github.com/cloudevents/spec/blob/main/cloudevents/spec.md?plain=1)
36. [Zendesk • Ticket metric events](https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_metric_events/)
37. [Zendesk • Time tracking](https://support.zendesk.com/hc/en-us/articles/4408828227098-Setting-up-the-Time-Tracking-app?page=1)
38. [Stripe • Webhook delivery](https://docs.stripe.com/webhooks)
39. [PostgreSQL • Numeric types](https://www.postgresql.org/docs/current/datatype-numeric.html)
40. [PostgreSQL • Queue semantics](https://www.postgresql.org/docs/current/sql-select.html)
41. [Temporal • Durable execution](https://docs.temporal.io/durable-execution)
42. [DuckDB • Parquet](https://duckdb.org/docs/data/parquet)
43. [PM4Py • Licensing](https://processintelligence.solutions/pm4py/)
44. [OpenTelemetry • Sensitive data](https://opentelemetry.io/docs/security/handling-sensitive-data/)
45. [PostgreSQL • Row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
46. [OWASP • Prompt injection](https://genai.owasp.org/glossary/prompt-injection/)
47. [4TU • BPI Challenge](https://community.data.4tu.nl/2019/11/22/bpi-challenge-making-available-data-from-industry-and-organizations-to-advance-in-the-field-of-process-analytics/)
48. [Microsoft Research • Sample ratio mismatch](https://www.microsoft.com/en-us/research/publication/diagnosing-sample-ratio-mismatch-in-online-controlled-experiments-a-taxonomy-and-rules-of-thumb-for-practitioners/?lang=zh-cn)
