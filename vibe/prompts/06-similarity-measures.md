# 06 — Similarity measures from the Week 6–8 lecture

**Prompt given to the assistant**

> Write `mediator/matching/measures.py`: every string similarity measure from
> our Week 6–8 lecture, implemented as the lecture defines it, so the bake-off
> compares like with like.
>
> **Edit distance (Levenshtein)**
>
> - The dynamic program `d(i,j) = min(d(i-1,j-1)+c, d(i-1,j)+1, d(i,j-1)+1)`.
> - The optimal-string-alignment Damerau variant, where an adjacent swap costs 1.
> - `ed_similarity = 1 - d / max(|x|, |y|)`.
>
> **Jaro and Jaro–Winkler**
>
> - Matching window `floor(max/2) - 1`.
> - `t` is the number of positions where the two common-character sequences
>   disagree, halved in the formula.
> - Jaro–Winkler is `(1 - PL*PW)*jaro + PL*PW`, with PW = 0.1 and PL capped
>   at 4.
>
> **Set-based measures**
>
> - q-grams padded with `#` (multiset).
> - Overlap, Jaccard and Dice on sets.
> - A `TfIdf` class: fit idf = ln(N/df) on a corpus of token lists, then cosine
>   between tf·idf vectors. Unknown tokens get the maximum idf.
>
> **Other measures**
>
> - Ratcliff–Obershelp, via difflib with autojunk off.
> - Soundex, in two flavours:
>   - the lecture slide's steps
>   - standard American Soundex, which also drops a second letter whose code
>     equals the first letter's
> - The hybrid measures the lecture names but does not teach:
>   - Monge–Elkan over word tokens, with a pluggable inner measure (default
>     Jaro–Winkler). Make it symmetric by averaging both directions.
>   - soft TF/IDF: tokens count as shared when the inner similarity ≥ θ,
>     weighted by that similarity.
>
> Use `rapidfuzz` as a fast path for Levenshtein, OSA, Jaro and Jaro–Winkler
> when it is installed, but only where it gives identical results. Check with
> a self-test that re-runs the lecture's worked examples:
>
> | Example | Expected |
> |---|---|
> | dva / dave | 2 |
> | David Smiths / Davidd Simth | 4 |
> | jon / john | Jaro 0.917 |
> | Vishwanathan / Vishvnahtan | Jaro 0.847, JW 0.908 |
> | dave / dav, padded bigrams | Jaccard 0.5 |
> | MATHEMATICS / MATEMATICA | RO 0.857 |
> | Banarjee, Benerji | B562 |
>
> Also add a `MEASURES` registry mapping display names to `f(a, b) -> [0,1]`
> for the plate bake-off.
