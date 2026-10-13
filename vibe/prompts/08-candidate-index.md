# 08 — Candidate generation (filter) and PPJoin

**Prompt given to the assistant**

> Write `mediator/matching/index.py`: the lecture's filter-and-verify, applied to
> number plates.
>
> **`PlateIndex(marks)`** over canonical registered marks. Candidate channels:
>
> 1. `exact`: hash lookup.
> 2. `lookalike`: the same `plate.confusable_key` (O/0, I/1, S/5, B/8, Z/2,
>    G/6, A/4 collapsed).
> 3. `qgram`: an inverted index over `#`-padded bigram **multisets**, with the
>    lecture's count filter. If ED(s,t) ≤ k, then
>    `overlap ≥ max(|G(s)|, |G(t)|) − q·k`, with k = 3 by default. Add the size
>    filter `||s| − |t|| ≤ k`. Count the multiset overlap exactly, using
>    `min(count_s, count_t)` per bigram.
> 4. `tfidf`: the top-K (default 20) plates by bigram TF-IDF cosine. Rare
>    bigrams carry the identity, the shared state code does not. Our bake-off
>    found this the strongest single measure.
>
> `candidates(query)` returns the candidate marks, the channels that proposed
> each one, and stats: how many were generated per channel, and the reduction
> ratio against comparing all pairs. Several OCR hypotheses can be passed at
> once; their candidate sets are unioned.
>
> Support `add(mark)` and `remove(mark)` so live inserts and deletes don't need
> a rebuild. Also add `cosine(query, mark)` and `qgram_overlap(query, mark)`
> for features.
>
> **`ppjoin(R, S, t)`**: a set-similarity join on Jaccard over bigram sets,
> using prefix filtering plus position filtering (Bayardo WWW'07, Xiao
> WWW'08).
>
> - Order tokens globally by increasing frequency.
> - The prefix length is `|r| − ceil(t·|r|) + 1`.
> - Index the prefixes of S, with token positions.
> - While probing, apply the position bound
>   `overlap_so_far + 1 + min(|r|−i−1, |s|−j−1) ≥ α`, where
>   `α = ceil(t/(1+t)·(|r|+|s|))`.
> - Verify the survivors exactly.
>
> Return the matching pairs, plus stats: candidates before verification,
> pairs verified, and the share pruned by position filtering. Cleansing uses
> it for its batch join of all reads against the register, and the evaluation
> uses it to show the reduction against nested loops.
