# 12 — Cleansing engine (rubric item 2)

**Prompt given to the assistant**

> Build `mediator/cleansing/`, an engine that finds every anomaly in the
> recorded data and repairs it, using the image data (the OCR passes stored with
> each camera read) and contextual information:
>
> - colour, make and model as the camera saw them
> - the register's particulars
> - owner names and chassis numbers
> - travel time between gantries
>
> The instructor will insert, delete and modify records and then check the
> result, so the engine must work on live data and a re-scan must come back
> clean.
>
> **Detectors.** Each issue carries:
>
> - kind, source, table, key, field
> - current value, proposed value
> - a probability and a decision (AUTO / REVIEW / FLAG)
> - structured evidence, and one plain sentence a person can read aloud
>
> | Code | What | How it is decided |
> |---|---|---|
> | A1 | Camera plate misread | Resolve the read from its stored OCR passes plus the camera's colour, make and model, with the trained matcher. Propose the resolved plate when it differs from `observed_mark`. |
> | A2 | Read that matches no registered vehicle | The matcher's P(none). A valid plate is an unregistered vehicle (a finding). Invalid text is junk, to quarantine. |
> | A3 | Context conflicts | Cloned plate: an impossible journey between two sightings, or sightings consistently showing another vehicle. Repaint: sightings consistently showing another colour; Bayesian update with the learned colour-confusion model, prior 1% that a register colour is stale. |
> | A4 | Agency record whose plate matches no registered vehicle | The record resolver: typing channel, owner name, chassis, description, colour. A policy of a genuinely unregistered vehicle must be left alone. |
> | A5 | Format anomalies | Each agency's house format, learned from its own data as the dominant `pattern_class`: lower case, padding, separators. |
> | A6 | Invalid values | Inverted cover dates. Status label contradicting the dates (rule `date_over_label`). |
> | A7 | Duplicate records | Identical policies under two references. |
> | A8 | Cross-source particulars | Name variants of the registered owner. Description naming another model; the camera's view of the vehicle decides between the agencies. Missing chassis filled from the register. |
> | A9 | Stale corrections | A read corrected earlier whose target no longer fits after a register change. |
>
> **Writes.**
>
> - Camera and MoT are local to the mediator, so write them directly.
> - Agency nodes are written through `/sql` with the node's write token, using
>   bound parameters only.
> - Never write when a node is down. Report it instead.
> - Every applied change goes to an audit log in a separate `cleansing.db`
>   (not `mot.db`: the schema matcher would pick it up). The log holds old
>   value, new value, who or what decided, and the evidence.
> - Any change can be undone, unless the record has changed since.
> - Decisions about records that stay as they are ("keep") are remembered with
>   a fingerprint of the record, so they reappear if the record later changes.
>
> **Speed.** A re-scan after one insert must not re-resolve 2000 reads. Cache
> each read's resolution with its candidate set. When the register changes,
> re-resolve only the reads whose candidates include a changed plate, or that
> an added plate would join.
>
> **Plumbing it needs.**
>
> - `source_gateway.py`: whole-table reads and guarded single-row writes for
>   any source. Local files are written directly; remote nodes through the
>   token. Columns are always reached through the schema mapping.
> - It also reports a data version per source, so the engine knows what
>   changed.
> - `matching/service.py`: loads the trained models once and keeps the plate
>   index in step with the register. It applies only the difference when the
>   register changes.
