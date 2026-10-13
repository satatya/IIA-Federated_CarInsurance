# 05 — Schema matching for the new attributes, with instance evidence everywhere

**Prompt given to the assistant**

> Our schema matcher (`mediator/schema_matcher.py`) discovers the column for
> each global attribute by lexical similarity, type compatibility and, for the
> plate column only, instance evidence (the share of sampled values that parse
> as plates). Extend it for Part B:
>
> 1. **New global attributes,** with descriptions in the same style:
>
>    | Attribute | Kind |
>    |---|---|
>    | `make` | text |
>    | `model` | text |
>    | `colour` | text |
>    | `vehicle_description` | text, insurer/police free text |
>    | `sighting_image` | text, image file reference |
>    | `raw_ocr_text` | text, the OCR engine's raw output |
>
>    Scopes:
>
>    | Source | Adds |
>    |---|---|
>    | RTO | make, model, colour |
>    | Insurance | owner (insured name), chassis, vehicle_description |
>    | Police | vehicle_description, colour |
>    | Camera | make, model, colour, vehicle_category, sighting_image, raw_ocr_text |
>
>    The camera now holds two plate-shaped columns (the recorded plate and the
>    raw OCR). Name evidence must keep `vehicle_mark` on the recorded one.
>
> 2. **Instance evidence for every attribute that has a recogniser.** Part A's
>    report named this as Part B work.
>
>    | Attribute | Recogniser |
>    |---|---|
>    | colour | share of values that map to a colour family (`catalog.colour_family`) |
>    | make | share that map to a canonical make |
>    | model | share containing a catalog model name |
>    | vehicle_description | contains a model name and is free text, unlike a bare make |
>    | sighting_image | share ending in an image extension |
>    | dates | parse as dates |
>
>    Sample each table **once** (one `SELECT * … LIMIT 60` per source, local or
>    through the node), so a remote node costs one round trip, not one per
>    column. Keep instance weight 0.6 for the plate key. Use a smaller weight for
>    the other attributes, so names still lead whenever they mean something.
>
> 3. Update `verify.GROUND_TRUTH` and the `matcher_eval.py` rename regimes with
>    the new columns, so the robustness harness covers them.
