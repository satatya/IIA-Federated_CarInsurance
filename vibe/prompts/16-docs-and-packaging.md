# 16 — README, Part B report, packaging

**Prompt given to the assistant**

> Write the documents and the packaging for the evaluation on Oct 21-23.
>
> - **`README.md` at the top of the repository: the run process from our
>   laptops.**
>   - Who runs what: Lucifer's laptop is the mediator and holds camera and
>     mot. Teammates host the RTO, insurance (Aaditya) and police nodes.
>   - First run on the mediator laptop, all local, then `rehearse.py`.
>   - Each teammate's node: the new bundle, token, start, tunnel or hotspot,
>     smoke test.
>   - Connecting the nodes through `.env`.
>   - A demo script for each rubric item, with concrete plates that work on
>     this build.
>   - The insert / delete / modify checks the instructor can make, with what
>     each should show.
>   - Resetting after a practice run, troubleshooting, and rebuilding and
>     retraining.
>   - Windows commands first; we all use Windows.
> - **`PARTB_REPORT.md`: the written justification.**
>   - The problem, and the pipeline with the lecture pages it follows.
>   - Why this combination of algorithms, with the cross-validated numbers
>     and their intervals from `models/EVALUATION.md`.
>   - The cleansing design and its results from `models/CLEANSING.md`.
>   - What the vibe-coding record holds.
>   - Limitations stated honestly.
>
>   Every number must come from the evaluation files, not from memory.
> - **`reset_demo.py`.** Put the mediator laptop's data back after a practice
>   run. Snapshot camera.db and mot.db in `pristine/` (the build takes the
>   snapshot). Clear the audit log and uploaded frames. Restore the local
>   copies of the node databases from the bundles.
> - **Requirements.**
>   - `requirements.txt` gains Pillow and rapidfuzz.
>   - The OCR engine goes in `requirements-ocr.txt`, installed by the run
>     scripts without failing the start if it cannot install.
>   - Training extras go in `requirements-train.txt`.
> - Move the Part A documents to `docs/part-a/`.
