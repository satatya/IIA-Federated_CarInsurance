# 03 — Data generator v2: context, images, real OCR, injected anomalies

**Prompt given to the assistant**

> Extend our Part A generator (`mediator/data_generator.py`, five SQLite sources
> with deliberately different vocabularies) for Part B. Keep everything Part A
> relied on:
>
> - The registration mark has a different column name and house format in each
>   agency.
> - Coverage is ragged: some vehicles are unregistered, some never insured.
> - Insurance is a dated history with gaps.
> - The police register holds only vehicles with something to report.
> - `mot.db` is the sink.
>
> Add a module `mediator/catalog.py` holding only data and simple lookups:
>
> - About 40 Indian-market models (Maruti Suzuki, Hyundai, Tata, Mahindra, Honda,
>   Toyota, Kia, two-wheelers, goods carriers, buses), each with make, body type
>   (one of Part A's six), trim variants, and "sibling" models a camera might
>   confuse it with (Swift/Dzire, Baleno/Glanza, Creta/Seltos …).
> - Make aliases (MARUTI, MSIL, MARUTI SUZUKI INDIA LTD → Maruti Suzuki …).
> - Colour families with manufacturer paint names ("Pearl Arctic White" →
>   white), and a realistic colour mix.
> - A camera colour-classifier confusion matrix (white↔silver, silver↔grey,
>   grey↔black, red↔orange/maroon …).
>
> New columns, each named in that agency's own vocabulary:
>
> | Source | New columns |
> |---|---|
> | RTO | `maker`, `model_name` (with trim), `body_colour` (paint name) |
> | Insurance | `insured_name`, `vehicle_desc` (insurer free text such as "MARUTI SWIFT VXI"), `chassis_no` (blank for some policies) |
> | Police | `vehicle_desc`, `vehicle_colour` |
> | Camera `anpr_read` | `frame_ref` (image file), `ocr_text` (raw OCR output, never edited), `ocr_passes` (JSON from four enhancement passes), `observed_mark` (the recorded plate, which cleansing may correct), `seen_colour`, `seen_make`, `seen_model`, `seen_type`, `cleanse_status` |
>
> **Camera images and OCR**
>
> - Every camera read gets a rendered plate image (`matching/plate_render.py`)
>   at a quality drawn from good 45%, fair 25%, poor 20%, bad 10%.
> - The recorded plate is the **real** single-pass OCR of that image
>   (`matching/ocr.read_camera_crop`). Store the four enhancement passes too.
> - The camera's colour, make and model calls go through the classifier
>   confusions.
> - Gantries get coordinates. Add three far-away gantries (Mumbai, Bengaluru,
>   Jaipur) so impossible journeys can be detected.
>
> **Injected anomalies.** Record each one in a ground-truth file that never
> leaves the mediator. All rates are configurable.
>
> 1. 30 near-twin plate pairs: two real, different vehicles whose plates differ
>    by one visually confusable character of the same class (B/E, O/Q, C/G, 3/8,
>    1/7, 5/6 …), with different make, model and colour.
> 2. Insurance:
>    - about 3% of plates mistyped (adjacent swap, dropped character, doubled
>      character, neighbouring key)
>    - about 20% in lower case (Part A's format noise)
>    - about 1.5% with cover dates in the wrong order
>    - about 1% duplicated rows
>    - about 15% of insured names spelled differently from the RTO (initials,
>      reordered, transliteration, typo)
>    - about 2% whose vehicle description names a different model
> 3. Police: about 3% of plates mistyped.
> 4. Six cloned plates: some reads of the plate show a different make, model and
>    colour. At least one of those reads is at a far gantry within two hours of
>    a genuine read.
> 5. Five repainted vehicles: every camera sees a colour different from the
>    RTO's.
> 6. About 20 junk camera reads that are not a plate at all.
>
> Also add `generate_match_dataset(...)`: labelled captures that do not go into
> any agency database. It should include reads of unregistered vehicles. It is
> used to train and evaluate the matcher. Everything is seeded and
> deterministic.
