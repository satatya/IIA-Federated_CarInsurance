# 01 — Plate text: normalisation, grammar and repair

**Prompt given to the assistant**

> Write `mediator/matching/plate_text.py` for our Indian number-plate project.
> Plates are canonicalised by Part A's `plate.canonical()`: upper case, no
> separators, for example `DL3CAB1234`. Raw strings arrive from three places:
> OCR (which may include the "IND" badge, stray punctuation and lower case),
> agency records in their own formats, and people typing.
>
> I need:
>
> 1. `normalise(raw)`: canonical alphanumeric upper case. Strip a leading `IND`
>    only when what follows still starts with a valid state code. Return None
>    for empty input.
> 2. The national grammar: a 2-letter state code from the real list of Indian
>    state and UT codes, then a 1–2 digit district, then a 1–3 letter series,
>    then a 4-digit number. `is_valid(mark)` checks the grammar *and* that the
>    state code is real. `parse(mark)` returns the four parts or None.
> 3. `repair(mark)`: OCR confuses letters and digits that look alike (O/0, I/1,
>    S/5, B/8, Z/2, G/6, A/4, D/0, Q/0, T/7, L/1). A string can break the grammar
>    only because a character sits in the wrong slot class, as with `DL3CA8I234`,
>    where 8 is in the letter series and I is in the number. Enumerate every way
>    of segmenting the string into the four slots. Substitute lookalikes only
>    where the slot class forces it. Return the grammar-valid repairs, each with
>    a cost and the list of substitutions, cheapest first. Never repair a
>    character whose class already fits its slot. Cap the number of
>    substitutions (default 3). Do not invent insertions or deletions here; the
>    matcher handles those.
> 4. `hypotheses(readings)`: take a list of `(raw_text, weight)` pairs from
>    several OCR passes. Normalise each, add its grammar repairs (weight
>    discounted by repair cost), merge duplicates by summing weight, and return
>    the hypotheses ranked by weight. Each hypothesis records whether it is
>    grammar-valid, the passes it came from, and the repairs applied.
> 5. `pattern_class(raw)`: describe how a raw value is written. One of
>    `hyphenated`, `spaced`, `compact`, with modifiers `lower` / `mixed` and
>    `padded`. Cleansing uses this to learn each agency's house format.
> 6. `format_as(mark, style)`: emit a canonical mark as hyphenated, spaced or
>    compact.
>
> Pure Python standard library only. Docstrings with small examples. No
> dependency on the rest of the mediator except `plate.py`.
