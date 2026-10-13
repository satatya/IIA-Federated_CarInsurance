# 04 — Cluster build v2 and node data versions

**Prompt given to the assistant**

> Two changes to the distributed set-up.
>
> **1. The node reports a data version.** The instructor will insert, delete and
> modify records, possibly straight into a teammate's database. The mediator
> must notice without anyone restarting anything. In `node_template/node_api.py`,
> `/health` should also return `data_version`: a short hash of the SQLite file's
> size and modification time, plus any `-wal` or `-journal` file. It must cost
> next to nothing, because `/health` is also our liveness probe. It must change
> after any committed write from any connection, including DB Browser or the
> node's own dashboard.
>
> **2. `cluster_build.py` v2:**
>
> - Call `data_generator.generate()`, which now returns `(stats, fleet)` and
>   writes `frames/` and `ground_truth.json`.
> - Generate the labelled matcher dataset (`generate_match_dataset`, about 3,000
>   captures) and the typed-noise queries. Save both under `models/`.
> - If `matching.train` is importable, train and evaluate the matcher at the end
>   of the build. Otherwise print how to run it later.
> - Keep the build id, manifest and per-node bundles as before.
> - **Keep** local copies of the shipped databases (Part A moved them aside).
>   All-local fallback mode needs them, and a configured node never silently
>   falls back to a local file anyway.
> - Print a summary of the injected anomalies.
> - Flags: `--vehicles`, `--match-reads`, `--workers`, `--skip-train`.
