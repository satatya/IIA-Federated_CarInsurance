# 09 — Context models: colour, make/model, names, journeys

**Prompt given to the assistant**

> Write `mediator/matching/context.py`. It holds the contextual evidence that
> breaks ties between near-identical plates and repairs agency records. Each
> attribute uses the measure its representation calls for (lecture slide 6).
>
> - **Colour.** `colour_family(text)` via the catalog. A `ColourModel`
>   learns P(camera reports c | true family f) from labelled captures, with
>   additive smoothing. It falls back to the catalog's confusion matrix when
>   untrained. `log_likelihood(seen, true)` returns 0 when the camera reported
>   UNKNOWN or the record has no colour, so missing evidence is neutral.
> - **Make and model.** `parse_vehicle(text, make_hint)` extracts
>   (canonical make, canonical model) from any vocabulary:
>
>   | Source | Example |
>   |---|---|
>   | RTO | maker "MARUTI SUZUKI", model_name "SWIFT VXI" |
>   | Insurer | "MARUTI SWIFT VXI", "Swift (Maruti)", "SWIFT VXi" |
>   | Police | "Swift (maruti)" |
>   | Camera | "Swift" |
>
>   Use the longest catalog model name contained in the text. If nothing
>   matches, fall back to fuzzy matching (Jaro–Winkler ≥ 0.92 per token).
>   `model_agreement(a, b)` scores 1.0 for the same model, 0.5 for a sibling
>   (Swift/Dzire, Baleno/Glanza), 0.15 for the same make, 0.0 for a different
>   make, and None when either side is unknown. Body type agrees or not.
> - **Names**, for insurer versus RTO owner. `name_similarity(a, b)` combines:
>   - symmetric Monge–Elkan with Jaro–Winkler inside, which handles reordered
>     names
>   - initials: "A. Basak" matches "Avi Basak" token-wise
>   - standard Soundex agreement on the surname, which handles transliteration
>     (Banarjee/Benerji)
>
>   Return a score and a short explanation.
> - **Journeys.** Gantry coordinates from the generator.
>   `travel_feasible(g1, t1, g2, t2)` uses great-circle distance, a 150 km/h
>   ceiling and 15 minutes of clock slack. It returns (feasible, km, implied
>   km/h). This is what flags a cloned plate seen in Delhi and Bengaluru an
>   hour apart.
