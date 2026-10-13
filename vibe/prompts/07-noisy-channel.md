# 07 — Learned noisy channel (weighted edit distance)

**Prompt given to the assistant**

> Our bake-off showed that hand-set lookalike costs do not beat plain
> Levenshtein. Real OCR errors are mostly dropped and extra characters, and
> fixed costs cannot know which. Write `mediator/matching/noisy_channel.py`: a
> weighted edit distance whose costs are **learned** from labelled
> (true plate, observed text) pairs. This is the lecture's Needleman–Wunsch
> generalisation with a substitution matrix.
>
> - Operations: match, substitute, delete a true character, insert a spurious
>   character, and transpose two adjacent characters (people swap; OCR rarely
>   does).
> - `fit(pairs, iterations=3)`: hard-EM.
>   1. Start from unit costs.
>   2. Viterbi-align every pair.
>   3. Count the operations.
>   4. Re-estimate the probabilities with additive smoothing over the
>      alphabet A–Z, 0–9 and deletion.
>   5. Set each cost to −log probability, then repeat.
>
>   Insertion is a per-position probability times a distribution over the
>   inserted character.
> - `cost(observed, truth)`: the Viterbi negative log-likelihood of the observed
>   string given the true plate.
> - `explain(observed, truth)`: the operation sequence, for showing evidence in
>   the UI. For example: `8→B (sub, p=0.21)`, `dropped 'J'`.
> - `top_confusions(n)` for the report.
> - `to_json` / `from_json`, so the trained model ships with the mediator.
>
> Two channels are trained:
>
> - `ocr`, on camera captures
> - `typing`, on mistyped plates; used to repair agency records
>
> Pure Python. The cost function is called about 50 times per query, so keep
> it fast for 8–11 character strings.
