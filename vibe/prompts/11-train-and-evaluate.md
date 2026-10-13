# 11 — Train and evaluate: the numbers behind the justification

**Prompt given to the assistant**

> Write `mediator/matching/train.py`, runnable as `python -m matching.train`.
> It trains everything the matcher ships with and produces the evidence for
> rubric item 1: why this combination of algorithms.
>
> **Data.** Inputs:
>
> - the registry, read from `rto.db` as built
> - `models/match_dataset.json`, labelled camera captures with real OCR,
>   including unregistered vehicles
> - `models/typed_queries.json`
> - `ground_truth.json`, for true colours and near-twin pairs
>
> **Split by vehicle, never by read:** 60/20/20 train/validation/test by a hash
> of the plate. The same vehicle never appears on both sides (lecture p83,
> pair leakage).
>
> **Train**
>
> - the OCR noisy channel, on (true plate, every OCR pass text) from the
>   training vehicles
> - the typing channel, on the training typed queries
> - the colour confusion model
> - the read scorer (conditional logit): temperature, then bands, on the
>   validation set
> - the record scorer, on records synthesised from training vehicles. Use the
>   generator's own error functions: typo plates, name variants, description
>   variants, chassis present 85%. Records of fresh, unregistered plates form
>   the none class.
>
> **Evaluate on the test vehicles only**
>
> 1. **Measure bake-off.** Rank the whole registry for each test capture's
>    recorded single-pass OCR text with every lecture measure:
>    - Levenshtein, Damerau, Jaro, Jaro–Winkler, bigram Jaccard
>    - bigram TF-IDF, Ratcliff–Obershelp, Soundex
>    - the learned noisy channel
>
>    Report top-1, top-5 and MRR on all registered captures, on the misread
>    subset, and on near-twin vehicles.
> 2. **Candidate generation.**
>    - pair completeness: the share of captures where the true vehicle is
>      among the candidates
>    - average candidates per read
>    - reduction ratio
>    - recall per channel
> 3. **Combination comparison,** on the same captures:
>    - (a) best single measure plus threshold
>    - (b) noisy channel alone
>    - (c) Fellegi–Sunter naive Bayes over binned features
>    - (d) conditional logit, string features only
>    - (e) conditional logit with context, single OCR pass
>    - (f) conditional logit with context and multi-pass hypotheses (the final
>      model)
>    - (g) gradient-boosted trees with isotonic calibration, pairwise, if
>      scikit-learn is installed
>
>    Metrics: top-1 accuracy on registered captures, correct abstention on
>    unregistered captures, twin-subset accuracy, decision mix (auto, review,
>    abstain), precision of auto decisions, expected cost, and calibration
>    error.
> 4. **Record repair** on the real injected agency errors in `ground_truth.json`:
>    the share fixed correctly, and the share of legitimate orphans (policies of
>    unregistered vehicles) left alone.
> 5. **PPJoin** on test captures against the registry: pairs verified against
>    nested loops, pair completeness, and time.
>
> Write the trained models and `eval_report.json` under `models/`, plus a
> readable `models/EVALUATION.md`. The mediator's "Why this algorithm" page and
> the Part B report read these files; nothing is typed in by hand.
