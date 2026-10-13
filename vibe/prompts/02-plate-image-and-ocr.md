# 02 — Plate images and OCR

**Prompt given to the assistant**

> Two modules, `mediator/matching/plate_render.py` and
> `mediator/matching/ocr.py`.
>
> **plate_render.py.** Render an Indian HSRP-style number plate as an image of a
> roadside camera capture:
>
> - white plate, black border, blue "IND" strip on the left
> - the mark in four groups (state, district, series, number), sized to fit
> - use the bundled font `mediator/assets/fonts/DejaVuSans-Bold.ttf`, so
>   rendering is identical on every laptop
>
> `render_plate(mark, quality, seed)` returns a PIL image plus the bounding box
> of the text region. The camera's plate localiser would hand the OCR that crop.
>
> Quality levels:
>
> | Level | Look |
> |---|---|
> | `clean` | Undistorted |
> | `good` | Slight tilt and blur |
> | `fair` | More blur, lower contrast, smaller |
> | `poor` | Night-like: low contrast, very small, sensor noise, mud spots |
> | `bad` | `poor`, plus motion blur and a smudge or bar over part of one character |
>
> Everything must be deterministic for a given seed: Python's `random.Random`
> plus a numpy Generator. Also add `to_jpeg_bytes(img, quality)`, and
> `degrade_photo(img, seed)` for testing uploaded photos.
>
> **ocr.py.** Wrap RapidOCR (`rapidocr_onnxruntime`, ONNX models bundled, works
> offline). Import it lazily. If it is missing, raise `OCRUnavailable` with a
> clear install message, so the mediator still starts without OCR.
>
> What we measured on this engine:
>
> - Its text detector fragments a plate at the spaces between groups.
> - Its default `text_score` of 0.5 silently drops short groups like "VY".
> - Recognition on a tight plate crop is fast (about 17 ms) and accurate.
>
> So:
>
> - `read_crop(img)` runs recognition only on an image that is already a plate
>   crop (set `use_text_det=False` for the call). It returns `(text, confidence)`.
> - `read_crop_passes(img)` runs `read_crop` over four variants: original, 3×
>   upscale with autocontrast, unsharp-masked, and binarised. It returns every
>   pass.
> - `read_image(img)` handles arbitrary images, such as a phone photo of a car:
>   1. Run detection with relaxed thresholds (`box_thresh` 0.3, `text_score` 0).
>   2. Drop the IND badge text.
>   3. Group the boxes into text lines by vertical centre.
>   4. Build candidate plate regions from single lines and from pairs of
>      adjacent lines (square plates have two rows).
>   5. Crop each region and run recognition-only on it.
>   6. Score each reading by confidence and by fit to the plate grammar
>      (`plate_text.is_valid` or `repair`).
>   7. Also run `read_crop_passes` on the best region.
>
>   Return a dict with every pass `{pass, text, normalised, confidence, valid}`,
>   the ranked hypotheses from `plate_text.hypotheses`, and timings.
>
> Thread safety: one engine per process behind a lock.
