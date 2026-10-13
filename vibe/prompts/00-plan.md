# Part B plan: data integration under uncertainty

*Group 4 · CSE656 · evaluation 21–23 Oct 2026 · written 13 Oct 2026*

This plan covers the three marked tasks (15 marks): noisy plate matching,
data cleansing, and the vibe-coding evidence. It builds on the federated Part A
system without breaking it.

It is grounded in measurements taken on 13 Oct: a real OCR engine run on
rendered plate images, and a bake-off of every measure in the Week 6–8 lecture.
**Nothing is implemented yet.** Implementation starts on the team's go-ahead.

---

## 0. What the instructor will check

| # | Rubric item | Marks | What we will show |
|---|---|---|---|
| 1 | From a scanned plate image, find every vehicle that approximately matches the noisy plate, and the reverse. Justify the algorithm or combination. | 5 | Image → OCR candidate readings → ranked vehicles with probabilities and the evidence behind each. Vehicle → every matching camera read (with its image) and every misspelled agency record. A measured comparison of all the lecture's measures, explaining why the chosen combination wins. |
| 2 | Cleanse the recorded data against the image and other context (model, colour, …) so that no anomalies, including noise, remain. | 5 | An anomaly scan sorted by type, then fixes driven by the image and context, a review queue, and an audit log with undo. A re-scan then shows **0 anomalies**. |
| 3 | Show the vibe-coding prompt, the generated code, and the changes we made to it. | 5 | The exact prompts, the code as the AI first produced it (kept unchanged in git), and highlighted diffs of each change we made, with the reason for it. |
| — | Tested live by inserting, deleting and modifying records. One chance. | — | Indexes refresh themselves whenever any node's data changes. A rehearsal script replays every likely instructor action against the real four-laptop setup. |

---

## 1. Evidence gathered before planning

### OCR on realistic plates

We rendered Indian HSRP-style plates (white plate, blue IND strip, condensed
bold type) at three quality levels, then degraded them with rotation, blur, low
contrast, low resolution, sensor noise and mud spots.

| Engine | Typical plates, exact reads | Poor plates, exact reads | Install on Windows |
|---|---|---|---|
| **RapidOCR** (ONNX, models bundled) | 43–57% single pass; **60%** multi-pass | 27–37% single pass; **70%** multi-pass | `pip` only, about 14 MB of models, works offline |
| Tesseract | 3 of 30 | 1 of 30 | Needs a separate system installer |

"Multi-pass" means reading four versions of the image (the original, 3× upscaled,
contrast-stretched, sharpened) and keeping the most-voted reading that fits the
plate grammar. It takes about 3 seconds per image, which is fine for a single
query in the demo.

**Real OCR errors are mostly dropped or extra characters, and whole groups go
missing on poor images.** Lookalike swaps such as O/0 are only part of it. Part
A's generator only simulated lookalike swaps, so the matcher has to handle
insertions, deletions and partial reads as well.

### Matching bake-off

We ran 160 real OCR outputs (only 44% of them exactly right) against two pools:
1,080 registered plates, and a *hard* pool that adds three near-twins of every
true plate (a lookalike twin, another one-character twin, and a twin with two
adjacent characters swapped).

| Measure (lecture) | Top-1, random pool | Top-1, hard pool | Top-5, hard pool |
|---|---|---|---|
| TF-IDF over character bigrams | **98.6%** | **95.2%** | 98.6% |
| Jaccard over bigrams | 97.9% | 89.7% | 99.3% |
| Levenshtein / Damerau | 96.6% | 89.7% | 98.6% |
| Ratcliff–Obershelp | 96.6% | 89.7% | 97.9% |
| Confusion-weighted edit distance (hand-set costs) | 96.6% | 89.7% | 97.3% |
| Jaro | 95.9% | 88.4% | 95.9% |
| Jaro–Winkler | 95.9% | 87.7% | 95.9% |
| Partial ratio (local alignment) | 97.9% | 71.9% | 98.6% |
| Soundex | 21.9% | 7.5% | 45.2% |

**Conclusions that drive the design:**

1. **String similarity finds the right vehicle but cannot decide alone.** The
   true plate is in the top 5 about 98% of the time. When near-twins exist,
   though, top-1 falls to 88–95%. Telling DL3CAB1234 from DL3CA81234 needs
   **context**: make, model, colour, and where and when the car was seen. This
   is the instructor's own example.
2. **TF-IDF over character bigrams is the best single measure.** Rare bigrams
   (district and series) carry the identity, while common ones (the state code)
   carry little. This is the lecture's Apple-vs-Corporation argument, applied to
   plates.
3. **Jaro–Winkler is a poor choice for plates.** Its prefix bonus rewards the
   shared state code, so plates from the same state score alike.
4. **Soundex is meaningless for plates**, which mix letters and digits. It
   belongs on owner names only.
5. **Hand-set lookalike costs do not help on their own.** By design they make a
   lookalike twin look identical to the true plate. Costs must be **learned from
   the OCR's actual errors** and combined with context.

---

## 2. Data changes: regenerate once, redistribute once

New columns keep Part A's rule that every agency names things differently, so
the schema matcher still has to *discover* them.

| Source | New columns (source-specific names) | Why |
|---|---|---|
| RTO `vehicle_register` | `maker`, `model_name`, `body_colour` | Context the plate matcher needs to break ties |
| Insurance `motor_policy` | `insured_name`, `vehicle_desc` ("MARUTI SWIFT VXI" style), `chassis_no` (sometimes missing) | Lets a misspelled policy plate be repaired from the owner name, chassis and vehicle description |
| Police register | `vehicle_desc`, `vehicle_colour` (from the FIR) | Context for theft records with mistyped plates |
| Camera `anpr_read` | `frame_ref` (image file), `ocr_text` (raw OCR, kept as evidence), `observed_mark` (the recorded plate, which is what gets cleansed), `seen_colour`, `seen_make`, `seen_model`, `seen_type`, `cleanse_status` | The scanned image and the camera's vehicle classifier |

**Realism**

- A catalog of Indian-market makes and models (Maruti, Hyundai, Tata, Mahindra,
  Honda, Toyota, Kia; plus Hero, Honda, Bajaj and RE two-wheelers), kept
  consistent with body type.
- A real colour distribution, with paint names mapped to colour families
  ("Pearl Arctic White" → white).
- About 30 deliberate near-twin plate pairs in the register, so the demo can
  show context breaking the tie.

**Images and OCR**

- Every camera read gets a rendered plate image.
- Each image is OCR'd once, at build time, by RapidOCR. The recorded plate is
  therefore genuine OCR output, not simulated noise.
- The camera's colour and model calls carry their own errors: white↔silver,
  silver↔grey, grey↔black at night, and sibling models confused.

**Noise in agency records**

- Policy and FIR plates with typos: two characters swapped, a missing
  character, a neighbouring key pressed.
- Owner names spelled differently across sources (Venketesh / Venktesh,
  Banarjee / Benerji).
- Vehicle descriptions written in different ways.
- Cover dates in the wrong order, and policy labels that go stale.
- Duplicate policies.
- Cases that look like cloned plates: a camera sees plate X on a red Honda City
  while the RTO says X is a white Swift.

**Ground truth** for every injected error is written to a file the mediator
keeps for evaluation only. It is never shipped to a node and never used at run
time.

**Consequence: there is a new build id.** All three teammates must re-download
their node bundle once. The node code also gains a data version in `/health`
(§5).

---

## 3. Rubric 1: the matching engine

The pipeline follows the lecture's modern architecture (p68 and p76): find
candidates, represent each pair as features, score, decide.

```
image ─► multi-pass OCR ─► readings that fit the plate grammar ─┐
typed noisy plate ──────────────────────────────────────────────┤
                                                                ▼
 CANDIDATES (filter: no true match may be lost)    exact canonical match
                                                   ∪ lookalike-key block
                                                   ∪ q-gram inverted index + count filter (ED ≤ 3) + size filter
                                                   ∪ top-K by character-bigram TF-IDF
                                                                ▼
 FEATURES per (reading, candidate)   string: learned noisy-channel log-likelihood, TF-IDF bigram cosine,
                                     Levenshtein/Damerau, Jaccard, grammar validity, OCR confidence
                                     context: colour-family agreement, make and model agreement,
                                     body type, whether the sighting's time and place are possible
                                                                ▼
 SCORE    calibrated probability over the candidates plus "none of these" (unregistered or unreadable)
                                                                ▼
 DECIDE   auto-resolve ≥ τ_high · review band · abstain         (lecture p81; τ set by error cost)
```

**Step 1: from the image to readings.** Run OCR on four image variants. Then:

- Normalise: upper case, strip the IND badge and separators.
- Apply the plate grammar: state, district, series, number.
- Repair the letter/digit slot only where the grammar is broken. For example,
  `8` in the letter series becomes `B`, and `O` in the number becomes `0`.

This produces up to k weighted readings. The OCR may also pick up other text in
a full car photo, so we keep the box that best fits the plate grammar. That
covers the case where the instructor brings a real photo.

**Step 2: candidates, with the lecture's scaling filters.**

- An inverted index over plate bigrams.
- The count filter `ov_q ≥ max(|Gq|) − q·k` (p45).
- The size filter (p53).
- The lookalike-key block.
- A TF-IDF retrieval channel (hybrid retrieval, p80).

The target is at least **99.5% of true vehicles kept, with at most 50
candidates per query**.

**Step 3: score.** We will compare four ways of combining the evidence:

- the best single measure with a threshold
- **Fellegi–Sunter** (named in the lecture)
- logistic regression
- gradient-boosted trees with isotonic calibration (p72)

The plate likelihood comes from a **noisy-channel edit distance whose costs are
learned from the OCR's real errors**. That is Needleman–Wunsch with an OCR
substitution matrix, again named in the lecture. We keep whichever combination
wins on held-out data.

Held-out means split by vehicle, with noise from a different process than the
training noise, so the evaluation does not leak (p83).

**The reverse direction ("vice-versa")**

- **Vehicle → scans:** every camera read whose recorded plate approximately
  matches, shown as an image gallery with probabilities.
- **Vehicle → records:** every misspelled insurance or police record that
  belongs to this vehicle.
- **Batch, all reads against all vehicles:** prefix filtering plus position
  filtering over bigrams ordered rarest-first (PPJoin, p57–65), so we do not
  compare all pairs. We report the reduction ratio and the share of true pairs
  kept.

**The justification deliverable** is a "Why this algorithm" page in the app,
backed by the bake-off table re-run at full scale. It answers four questions:

- what each lecture measure scores on our real OCR noise
- why Soundex, Jaro–Winkler and partial ratio fail on plates
- why string matching alone stops at about 90–95% once near-twins exist
- what context adds on top

---

## 4. Rubric 2: cleansing

**Anomaly catalogue**

Each detector reports the record, the evidence, the proposed fix, a confidence
and the method used.

| Code | Anomaly | Fix, and the evidence used |
|---|---|---|
| A1 | Noisy camera plate: the recorded plate is not a registered vehicle | Resolve it with the matcher, using the image re-read and the context. Set `observed_mark` to the true plate, and keep `ocr_text` and the image as evidence. |
| A2 | No vehicle can be resolved | Label the read as unregistered or unreadable, rather than leaving the noise in place |
| A3 | A confident plate match whose context conflicts, e.g. the camera says red City but the RTO says white Swift | Several sightings agree with the RTO → camera misclassification; correct the camera attributes. Consistently different across sightings → possible cloned plate or repaint; flag it. |
| A4 | An insurance or police plate that matches no registered vehicle | Match on chassis number (deterministic) if present. Otherwise use plate similarity, plus the owner name (Jaro–Winkler / Monge–Elkan / Soundex), plus the vehicle description. Then correct the plate. |
| A5 | A record that breaks its own agency's format (lower case, stray spacing) | Normalise it to that agency's convention. Differences *between* agencies are not anomalies; the mediator already handles them. |
| A6 | Invalid values: bad plate grammar, cover dates in the wrong order, future dates, a stale "Active" label | Rule-based fixes (date beats label) |
| A7 | Duplicate policies or duplicate registrations (same chassis) | Merge or flag |
| A8 | Particulars that differ across sources (vehicle description, owner name) | Standardise to the authoritative source (RTO for registration particulars), recording where each value came from |
| A9 | A resolution that has gone stale after an insert, delete or modify (it points at a vehicle that no longer exists or no longer fits) | Re-resolve it |

**Flow**

1. **Scan** and report counts by type and source.
2. **Auto-apply** every fix at or above τ_high.
3. Send the rest to a **review queue**, where they are accepted or rejected in
   the UI.
4. **Re-scan**, which must show 0 anomalies.

Every change is written to an audit log in `mot.db`: before and after values,
evidence, probability, method and time. Each change has an **undo**, which is
the lecture's "unmerge" governance (p85).

**Writing back**

- Camera fixes are written directly, because the camera data is on the
  mediator laptop.
- Agency fixes go through that agency's node using its write token.
- A view-only mode, where nothing is written back to the sources, stays
  available as a switch.

**Uncertainty flows into the verdicts.** A read resolved with p = 0.93 to an
uninsured vehicle becomes "UNINSURED, confidence 0.93". A read in the review
band is shown as needing adjudication. Part A already plumbs the confidence
fields for exactly this.

---

## 5. Surviving live insert, delete and modify (one chance)

- **Self-refreshing indexes.** Each node's `/health` reports a data version.
  Before any match or cleanse, the mediator compares versions and rebuilds the
  plate index, bigram statistics and linkage index if anything changed. No
  restart or manual sync is needed, even if the instructor edits a teammate's
  database directly.
- **Cleansing is deterministic and idempotent.** Re-scanning after any change
  re-checks every earlier fix (A9).
- **Insert, modify and delete work on every source,** through the mediator's
  pages and each node's own dashboard.
- **A rehearsal script (`rehearse.py`)** replays the likely instructor actions
  against the real cluster and prints PASS or FAIL for each:
  - insert a noisy camera record, then match and cleanse it
  - insert a near-twin vehicle, so context has to decide
  - change a vehicle's colour, so a conflict is detected
  - delete a vehicle, so stale resolutions are re-checked
  - insert an insurance record with a mistyped plate, so it gets repaired
  - upload an image
  - run a reverse query

  We run it on all four laptops before demo day.
- **Demo network.** Use the phone hotspot on a local network (RUNBOOK Part 8),
  not campus-wifi tunnels.

---

## 6. Rubric 3: vibe-coding evidence

- `vibe/prompts/NN-module.md` holds the exact prompt given to the AI for each
  module.
- The generated code is committed **unchanged** as `generated: <module>`.
- Every change after that is a separate commit, `reviewed: <why>`, covering bug
  fixes, accuracy, security and performance.
- `vibe/CHANGES.md` and a "Vibe coding" page in the app show, side by side, the
  prompt, the generated code and the highlighted diff, with the reason for each
  change.
- Each teammate should be able to explain two or three of the changes, since
  the instructor picks people at random.

---

## 7. Every lecture technique, and how we use it

| Lecture (page) | Use in Part B | If not used, why |
|---|---|---|
| Normalisation, typed parsing, contextual dictionaries, units (p4) | Plate normalisation, colour and make/model dictionaries, date parsing | — |
| "The representation decides the algorithm" (p6) | A different measure for each attribute: plates by edit distance plus TF-IDF; names by Jaro–Winkler, Monge–Elkan and Soundex; descriptions by word TF-IDF; colour as categories with a confusion matrix; chassis by exact match | — |
| Exact, normalised and rule-based matching (p10–11) | Grammar repair, maker abbreviations (MARUTI SUZUKI → Maruti), colour synonyms | — |
| Edit distance and its dynamic program (p16–19) | Core plate measure; Damerau for swapped characters in typed records; learned costs for OCR | — |
| Jaro and Jaro–Winkler (p20–22) | Owner names | **Not for plates:** the prefix bonus rewards the shared state code (measured) |
| Overlap, Jaccard, TF-IDF (p24–31) | Character-bigram TF-IDF for plates (best single measure); word TF-IDF for vehicle descriptions | — |
| Ratcliff–Obershelp (p33) | Kept in the bake-off for comparison | No gain over TF-IDF (measured) |
| Soundex (p36–37) | Indian surnames in owner-name matching | **Not for plates** (22% top-1) |
| Filter and verify; q-gram count filter; inverted index; size filter (p43–53) | Plate candidate generation | — |
| Prefix and position filtering (p55–65) | Batch join of all reads against all vehicles during cleansing | — |
| ML pipeline, pair classification, features, GBDT (p68–72) | Our scorer and its feature vector; GBDT is one of the candidate models | — |
| Training pairs and hard negatives (p70, p78) | Near-twin plates and sibling models as hard negatives | — |
| Bi-encoders, cross-encoders, contrastive learning, ANN (p73–79) | — | Overkill for 10-character strings at about 1,000 vehicles. The lecture's own takeaway: keep classical similarities, and add DL only where rules miss interactions. |
| Hybrid retrieval (p80) | Lexical channels (q-gram, TF-IDF) and rule channels (lookalike key, grammar), unioned | — |
| Calibration bands (p81) | The decide step: auto-resolve, review, abstain | — |
| Evaluate each stage separately; avoid leakage (p82–83) | Recall and reduction ratio for candidates; top-1, MRR, precision/recall and calibration for scoring; split by vehicle and by noise process | — |
| LLMs as assistants, not the authority (p84) | Used for vibe coding only, never in the decision path | — |
| Production architecture with audit and unmerge (p85) | The pipeline, the audit log and undo | — |

---

## 8. Additions to the interface

- **Plate Search.** Upload an image or type a noisy plate. See the OCR readings,
  then the ranked candidate vehicles with probability bars and the evidence
  behind each (string, colour, model, prior), and the decision band.
- **Reverse lookup.** Pick a vehicle and see the gallery of matching scans and
  any misspelled records.
- **Data Quality.** The anomaly dashboard, a cleanse button, the review queue,
  and the audit log with undo.
- **Why this algorithm.** The bake-off table and calibration results.
- **Vibe coding.** Each prompt, the generated code and the highlighted diff.

---

## 9. Timeline (13 Oct → 21 Oct)

| Day | Work |
|---|---|
| 14–15 Oct | Data generator v2: attributes, images, OCR, injected noise, ground truth. Node data version. Schema matcher extended to the new attributes, which must still map 100% correctly. |
| 16–17 Oct | Matcher: multi-pass OCR, candidates, features, scorers, evaluation harness, full bake-off. API, Plate Search and Reverse lookup pages. |
| 18 Oct | Cleansing: detectors, apply, review queue, audit log, undo, Data Quality page |
| 19 Oct | Vibe-coding evidence pack, Part B report, rehearsal script. Send the new bundles to teammates. |
| 20 Oct | Full four-laptop rehearsal on a hotspot; fix whatever it finds |
| 21 Oct | Evaluation window opens |

---

## 10. Decisions for the team (recommended defaults)

1. **Regenerate the data** with make, model, colour and images. Every teammate
   re-downloads their bundle once. *Default: yes. Rubric 2 depends on this
   context.*
2. **How cleansing writes back.** *Default: camera fixes written directly;
   agency fixes through their node token, with audit and undo; a view-only
   switch kept available.*
3. **OCR engine.** *Default: RapidOCR, installed with pip. Image upload in the
   UI. Typed plate as a fallback. Tesseract optional.*
4. **Python version on all four laptops.** Needs 64-bit Python 3.10–3.13 so the
   OCR runtime installs. *To check before 19 Oct.*

## 11. Risks

| Risk | Mitigation |
|---|---|
| OCR runtime fails to install on a teammate's laptop | Only the mediator laptop runs OCR. Nodes need nothing new beyond the bundle. Typed input always works. |
| The instructor brings a real photo, not a rendered one | RapidOCR detects text anywhere in the photo, and we keep the box that fits the plate grammar. Test on a few real-style photos before the demo. |
| Synthetic data inflates the accuracy figures | Evaluate on a noise process the scorer never trained on, report results by image-quality level, and say plainly where the claims stop |
| A node is down on the day | Part A's behaviour holds: abstain, never accuse. The rehearsal script checks it. |
