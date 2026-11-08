# Mediator

The run process, the demo script and the instructor's checks are in the
[README at the top of the repository](../README.md). The justification is in
[PHASE3_REPORT.md](../PHASE3_REPORT.md) for Phase 3 and
[PARTB_REPORT.md](../PARTB_REPORT.md) for Part B.

Quick reference, from this folder:

```powershell
.\run_mediator.bat          # start on http://localhost:8000 (installs on first run)
python rehearse.py          # dress rehearsal on a local cluster: 32 checks, 10 of them Phase 3's
python reset_demo.py        # back to the built data after a practice run
python -m phase3.evaluate   # Phase 3 evaluation -> phase3\EVALUATION.md
```

The rehearsal starts the three agency nodes and a copy of the mediator, which
starts its own camera, MoT and web nodes, each on its own port and database.

The Part A README for this folder is in `docs/part-a/mediator-README.md`.
