# 13 — Integration: live data, API v2, Part A views made noise-aware

**Prompt given to the assistant**

> Wire the matcher and the cleansing engine into the running mediator.
>
> 1. **Freshness.** The instructor will insert, delete and modify records,
>    some on a teammate's laptop through the node dashboard, and expects the
>    mediator to see the change at once.
>    - Before any query, compare each source's data version (the node's
>      `/health` `data_version`, or the local file's stat). Throttle this to
>      once every ~2 seconds.
>    - When a version moves, rebuild Part A's linkage index and refresh the
>      matcher's register. The plate index changes only by the difference.
>    - No restart, no `/sync`.
> 2. **API v2.** Everything returns its evidence:
>    - `POST /api/v2/match/plate`: typed plate plus optional colour, make,
>      model and type. Returns ranked vehicles with probabilities, the decision
>      band, and why.
>    - `POST /api/v2/match/image`: an uploaded image, as base64 JSON. Runs OCR
>      over all passes, then matches.
>    - `GET /api/v2/match/vehicle/{plate}/reads` (the vice-versa direction):
>      every camera read that may show this vehicle, exact or approximate,
>      with thumbnails.
>    - `GET /api/v2/match/vehicle/{plate}/records`: agency records naming it,
>      exactly or through a typo.
>    - Data quality:
>      - `GET /api/v2/quality/scan`
>      - `POST /api/v2/quality/apply`, for all AUTO fixes or named ones
>      - `POST /api/v2/quality/review/{id}`
>      - `GET /api/v2/quality/log`
>      - `POST /api/v2/quality/undo/{change_id}`
>    - `POST /api/v2/camera/read`: insert a sighting, from an image or from
>      text, so the instructor can add a noisy read live.
>    - `GET /api/v2/camera/read/{id}` and `DELETE /api/v2/camera/read/{id}`.
>    - `GET /api/v2/eval`: the training report. `GET /api/v2/vibe`: the
>      vibe-coding record.
>    - `GET /frames/...`: the plate images.
> 3. **Part A views.**
>    - A vehicle's view gains "probable sightings": reads that are not an
>      exact match but that the matcher attributes to it.
>    - Reads cleansing marked as a clone or junk are excluded from the
>      vehicle's own sightings.
>    - The unresolved-reads list shows the matcher's best guess and decision
>      for each read.
>
> Keep Part A's rules. An unreachable node is never evidence, and a write to
> a node that is down fails loudly.
