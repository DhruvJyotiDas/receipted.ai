# Benchmark (synthetic)

> Synthetic correctness benchmark. Business accuracy is unvalidated until independently labelled customer records exist. No competitor is compared.

Generated 2026-12-18T05:44:43+00:00 from `troi_core.synth` (1200 journeys, seed 2027); Python 3.12.10, 21.6 s.

## How to read this

- The policy packs and the generator share one event vocabulary, so a near-perfect rules score is expected and is a **consistency check**, not evidence of accuracy on real data. The useful signals are where methods disagree, the gap to status-only reporting, and anything rules miss.
- `pending` means no outcome assigned yet (waiting on declared evidence, or routed to a person). For a refund whose settlement never became final, withholding the label is the correct response.
- `unannotated` strips intent and slot annotations from turns, so loop detection must work from text alone (English, Hinglish and Devanagari paraphrases).
- Net MAE compares the value under each method's label with the value under the intended label, in the workspace currency per transaction. Methods that answer few cases are reported but excluded from the financial gate, because a small error on a small subset is not comparable.

## Scenario: annotated

1519 transactions; class support errored 77, looped 207, no_answer 57, pending 67, success 1010, wrong 101.

### Split by time (train 1040, test 479)

| Method | Macro-F1 (95% CI) | Wrong recall (95% CI) | Coverage | Abstentions | Net MAE | Signed bias | Valued |
|---|---|---|---|---|---|---|---|
| status_only | 0.483 (0.479–0.486) | 0.000 (0.000–0.000) | 1.000 | 0 | 0.6210 | 0.6210 | 434 |
| similarity | 0.225 (0.214–0.235) | 0.000 (0.000–0.000) | 0.328 | 322 | 0.1654 | 0.1654 | 136 |
| supervised | 0.506 (0.502–0.510) | 0.000 (0.000–0.000) | 0.228 | 370 | 0.0000 | 0.0000 | 109 |
| rules | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 434 |
| hybrid | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 434 |

### Split by customer (train 1094, test 425)

| Method | Macro-F1 (95% CI) | Wrong recall (95% CI) | Coverage | Abstentions | Net MAE | Signed bias | Valued |
|---|---|---|---|---|---|---|---|
| status_only | 0.485 (0.481–0.488) | 0.000 (0.000–0.000) | 1.000 | 0 | 0.5408 | 0.5408 | 392 |
| similarity | 0.226 (0.218–0.237) | 0.000 (0.000–0.000) | 0.355 | 274 | 0.1744 | 0.1744 | 129 |
| supervised | 0.505 (0.501–0.510) | 0.000 (0.000–0.000) | 0.249 | 319 | 0.0000 | 0.0000 | 106 |
| rules | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 392 |
| hybrid | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 392 |

### Split by journey (train 1021, test 498)

| Method | Macro-F1 (95% CI) | Wrong recall (95% CI) | Coverage | Abstentions | Net MAE | Signed bias | Valued |
|---|---|---|---|---|---|---|---|
| status_only | 0.484 (0.481–0.488) | 0.000 (0.000–0.000) | 1.000 | 0 | 0.6985 | 0.6985 | 461 |
| similarity | 0.230 (0.221–0.239) | 0.000 (0.000–0.000) | 0.349 | 324 | 0.2586 | 0.2586 | 145 |
| supervised | 0.507 (0.503–0.512) | 0.000 (0.000–0.000) | 0.233 | 382 | 0.0000 | 0.0000 | 116 |
| rules | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 461 |
| hybrid | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 461 |

Review routing: 67 transactions (4.4%); at 4 min each and 24.00/h that is about 107.20 (assumption, not measured).

Similarity calibration (time split): expected calibration error 0.0 over 157 of 157 scored test cases (3 score bins, fitted on the train split; bins with fewer than 10 training examples stay uncalibrated and are excluded from the error).

## Scenario: unannotated

1519 transactions; class support errored 77, looped 207, no_answer 57, pending 67, success 1010, wrong 101.

### Split by time (train 1040, test 479)

| Method | Macro-F1 (95% CI) | Wrong recall (95% CI) | Coverage | Abstentions | Net MAE | Signed bias | Valued |
|---|---|---|---|---|---|---|---|
| status_only | 0.483 (0.479–0.486) | 0.000 (0.000–0.000) | 1.000 | 0 | 0.6210 | 0.6210 | 434 |
| similarity | 0.225 (0.214–0.235) | 0.000 (0.000–0.000) | 0.328 | 322 | 0.1654 | 0.1654 | 136 |
| supervised | 0.506 (0.502–0.510) | 0.000 (0.000–0.000) | 0.228 | 370 | 0.0000 | 0.0000 | 109 |
| rules | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 434 |
| hybrid | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 434 |

### Split by customer (train 1094, test 425)

| Method | Macro-F1 (95% CI) | Wrong recall (95% CI) | Coverage | Abstentions | Net MAE | Signed bias | Valued |
|---|---|---|---|---|---|---|---|
| status_only | 0.485 (0.481–0.488) | 0.000 (0.000–0.000) | 1.000 | 0 | 0.5408 | 0.5408 | 392 |
| similarity | 0.226 (0.218–0.237) | 0.000 (0.000–0.000) | 0.355 | 274 | 0.1744 | 0.1744 | 129 |
| supervised | 0.505 (0.501–0.510) | 0.000 (0.000–0.000) | 0.249 | 319 | 0.0000 | 0.0000 | 106 |
| rules | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 392 |
| hybrid | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 392 |

### Split by journey (train 1021, test 498)

| Method | Macro-F1 (95% CI) | Wrong recall (95% CI) | Coverage | Abstentions | Net MAE | Signed bias | Valued |
|---|---|---|---|---|---|---|---|
| status_only | 0.484 (0.481–0.488) | 0.000 (0.000–0.000) | 1.000 | 0 | 0.6985 | 0.6985 | 461 |
| similarity | 0.230 (0.221–0.239) | 0.000 (0.000–0.000) | 0.349 | 324 | 0.2586 | 0.2586 | 145 |
| supervised | 0.507 (0.503–0.512) | 0.000 (0.000–0.000) | 0.233 | 382 | 0.0000 | 0.0000 | 116 |
| rules | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 461 |
| hybrid | 1.000 (1.000–1.000) | 1.000 (1.000–1.000) | 1.000 | 0 | 0.0000 | 0.0000 | 461 |

Review routing: 67 transactions (4.4%); at 4 min each and 24.00/h that is about 107.20 (assumption, not measured).

Similarity calibration (time split): expected calibration error 0.0 over 157 of 157 scored test cases (3 score bins, fitted on the train split; bins with fewer than 10 training examples stay uncalibrated and are excluded from the error).

## Cost allocation: flat versus measured

319 transaction shares across 7 weekly pools; mean absolute difference 0.3831 USD per transaction; applicable cost covered 100.0%. Measured allocation follows recorded active seconds; flat splits each pool equally across the transactions that used it. The difference is how far a flat split misstates each share; it is not an accuracy figure.

## Proposed gates

- **annotated**: outcome quality on synthetic data macro-F1 1.0, wrong recall 1.0 (goal met on synthetic: True; not validated: no labelled real cases available). Financial: hybrid MAE 0.0000 vs strongest applicable baseline status_only 0.6210 (low-coverage methods excluded: similarity, supervised) (met on synthetic: True; not validated: synthetic only).
- **unannotated**: outcome quality on synthetic data macro-F1 1.0, wrong recall 1.0 (goal met on synthetic: True; not validated: no labelled real cases available). Financial: hybrid MAE 0.0000 vs strongest applicable baseline status_only 0.6210 (low-coverage methods excluded: similarity, supervised) (met on synthetic: True; not validated: synthetic only).
