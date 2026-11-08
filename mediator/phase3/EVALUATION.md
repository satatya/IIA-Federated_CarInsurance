# Phase 3 evaluation

Generated 2026-11-08 08:31 by `python -m phase3.evaluate`, against `gt_phase3.json` (the generator's truth, never shipped). Data reference date 2026-10-13.

## 1. Each database: tables and FK-PK edges

| Database | Tables | Declared FK-PK | Discovered from the data | Rows |
|---|---|---|---|---|
| rto | 7 | 6 | — | 5,466 |
| insurance | 7 | 6 | — | 4,153 |
| police | 8 | 5 | theft_and_scrap_register.case_ref -> fir.fir_no | 1,566 |
| camera | 5 | 4 | anpr_read.gantry_location -> gantry.gantry_name | 4,336 |
| mot | 5 | 3 | — | 6,066 |

Declared edges come from PRAGMA foreign_key_list; discovered ones are inclusion dependencies the node finds in its own data.

## 2. Context discovered for 60 seed vehicles (stolen, in accidents, challaned, ordinary)

| Variant | Precision | Recall: the vehicle and its events | Recall: one step beyond | Rows returned | Rows shipped | Rows held by the nodes | Sub-queries | Time |
|---|---|---|---|---|---|---|---|---|
| pushdown with relevance control (ours) | 97.2% | 97.7% | 50.8% | 31 | 59 | 21,587 | 10 | 46 ms |
| one round only (no 'beyond') | 98.2% | 97.7% | 12.4% | 27 | 37 | 21,587 | 5 | 21 ms |
| no relevance control (decay 1, no threshold, no fan-out cap) | 8.8% | 98.1% | 98.2% | 678 | 798 | 21,587 | 11 | 141 ms |

Relevant = rows truly about the vehicle (its registration, owners, policies, claims, FIRs and their parties, challans, sightings, inspections) and, one step beyond, rows about the other vehicle in its FIRs and its owners' other vehicles. Lookup tables are left out of both counts. A naive mediator ships every row held.

## 3. Questions with no key: the selection phase

| Question | Vehicles in the truth | Found | Precision | Recall | Rows shipped (semi-join) | Rows if every condition shipped its matches |
|---|---|---|---|---|---|---|
| Stolen Grand i10 Nios cars | 5 | 5 | 100.0% | 100.0% | 36 | 76 |
| Pending challans of stolen vehicles | 6 | 6 | 100.0% | 100.0% | 51 | 323 |
| Scrapped vehicles | 30 | 30 | 100.0% | 100.0% | 30 | 30 |

Recall is over at most the 12 vehicles the context follows. The semi-join ships the most selective node's match set and restricts the next node to those plates.

## 4. Documents found with the context

| Ranking | P@5 | P@10 | MRR | nDCG@10 | Recall@20 | Queries |
|---|---|---|---|---|---|---|
| words only (BM25) | 36.7% | 21.3% | 0.945 | 0.620 | 55.9% | 55 |
| keys only (exact and approximate) | 68.0% | 42.5% | 1.000 | 0.956 | 91.9% | 55 |
| the nodes' ranking (keys + words) | 56.0% | 30.9% | 1.000 | 0.821 | 84.5% | 55 |
| verified at the mediator (ours) | 70.9% | 46.2% | 1.000 | 0.997 | 100.0% | 55 |

Relevant documents: about the vehicle, its FIRs, claims or challans (grade 2) or its owners (grade 1). Of the documents integrated after verification, 98.3% are truly relevant; 4 were attached with no plate or number at all (same model, place and week).

## 5. People matched across RTO, insurer and police (held-out half)

| Method | Precision | Recall | F1 | True matches found | False matches |
|---|---|---|---|---|---|
| name similarity alone (>= 0.9) | 94.6% | 99.4% | 97.0% | 510 | 29 |
| rules P1-P4 only | 100.0% | 99.8% | 99.9% | 512 | 0 |
| Fellegi-Sunter alone | 100.0% | 100.0% | 100.0% | 513 | 0 |
| rules, then Fellegi-Sunter (ours) | 100.0% | 100.0% | 100.0% | 513 | 0 |

Blocking (same phone, surname block, first-name block or vehicle) kept 13,212 of 1,505,993 cross-agency pairs (reduction 99.1%) and 100.0% of the true pairs. Fellegi-Sunter m and u fitted on the other half of the people; decisions by rule: {'P1': 448, 'P2': 5454, 'P3': 64, 'P4': 447, 'FS': 229}; 0 pairs left for review.

## 6a. Questions read by the RDR rules

| Slot | Correct | Of |
|---|---|---|
| key | 23 | 23 |
| intents | 24 | 24 |
| status | 6 | 6 |
| filter | 21 | 21 |
| window | 6 | 6 |
| no spurious filter | 1 | 1 |
| whole question | 39 | 39 |

Failures: none

## 6b. Composite addresses elementised by RDR (against the true address)

| Agency | Records | Area | City | PIN (read or inferred) | House number | Commonest patterns |
|---|---|---|---|---|---|---|
| rto | 1297 | 100.0% | 100.0% | 100.0% | 100.0% | ^KACSP (828), ^K+BACSP (334), ^K+BBACSP (91) |
| insurance | 820 | 100.0% | 100.0% | 99.6% | 100.0% | ^KACP (288), ^+BACP (109), ^ACP (103) |
| police | 209 | 100.0% | 100.0% | 98.1% | 100.0% | ^KLAC (61), ^LAC (39), ^+BLAC (36) |

Pattern symbols as in the lecture: ^ number, K block, B building, T street, A area, C city, S state, P PIN, L landmark, + unknown.

## 6c. Insurers' police-report references read as FIR numbers

| References | Read correctly | By rule |
|---|---|---|
| 17 | 17 | F2: 9, F1: 5, F3: 2, F4: 1 |

## 7. A million challans at the police node

| Challans | /context time | Rows examined | Rows returned | Query plan | Reading the table instead | Payload of shipping it |
|---|---|---|---|---|---|---|
| 1,000,603 | 1.4 ms | 44 | 8 | SEARCH challan USING INDEX p3_ix_ch_plate (<expr>=?) | 2,044 ms | 110.7 MB |

The plate lookup is a B-tree search on an expression index; what leaves the node is bounded by the request, not by the size of the table.
