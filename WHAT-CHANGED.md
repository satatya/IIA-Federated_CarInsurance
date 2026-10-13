# What was wrong, and what changed

Measurements below come from running the previous build and this one against the
same three nodes behind a proxy adding 180 ms to every request, which is roughly
what a free Pinggy tunnel costs. The reference column is the same mediator with
all five sources on one machine.

---

## 1. Every remote query failed, and the failure read as "no record"

The nodes accepted a `params` field and then ignored it:

```python
result = conn.execute(text(body.query))     # params dropped
```

So a parameterised lookup came back as

```
A value is required for bind parameter 'v0'
```

and the mediator turned that into `return []` — which it could not distinguish
from an agency that genuinely holds nothing. The register appeared empty, so
every vehicle looked unregistered and uninsured. In the previous build, a page of
25 vehicles came back **25 `SUSPICIOUS` out of 25**.

This is the one that made the demo "not perform as expected", and it is the worst
kind of bug for this project: it did not crash, it produced confident wrong
accusations.

**Fixed.** Parameters are bound. Every failure path now raises instead of
returning an empty list, and the wrapper reports `unavailable` rather than
`absent`. `smoke_test.py` checks the bound-parameter case explicitly.

## 2. Remote sources lost almost all of their schema mapping

The local reflector normalises SQL types into coarse kinds (`text`, `date`,
`number`). The node's `/schema` returned raw SQL types (`VARCHAR`, `DATE`), so
the matcher's type-compatibility check saw an unknown kind, scored zero, and
dropped nearly every attribute below the threshold. For the insurance node,
**six of seven attributes went unmapped, including the join key** — which in turn
made the whole source unusable.

**Fixed.** Remote types go through the same normaliser as local ones. Schema
matching is back to 32/32, measured over the network.

## 3. The nodes were serving stub data

Each node's `node_api.py` ran a `CREATE TABLE IF NOT EXISTS` on startup, and the
mediator's `/api/v1/seed` pushed a handful of rows into it with string-built SQL.
The submitted node databases hold **3 RTO rows, 3 insurance rows and 2 police
rows**, under invented table names (`insurance_policies`, `stolen_vehicles`)
that do not match the real schema.

Worse, the stub columns were named `vehicle_mark`, `owner`, `registered_on` —
the mediator's *global* vocabulary. A node whose columns already match the global
schema hands the schema matcher its own answer key, which is precisely the
criticism the report makes of the original build.

**Fixed.** Stub creation is gone and `/api/v1/seed` is retired. A node refuses to
start if its database is missing, holds fewer than ten rows, or has a column
named with the global vocabulary. `cluster_build.py` generates all five sources
in one run, stamps them with a build id, and packs one bundle per machine; every
node reports its build id and the Federation tab flags a mismatch.

An empty node is more dangerous than an offline one, which is why refusing to
start is the right failure: a reachable empty register is read as evidence.

## 4. It was slow because every vehicle cost its own round trips

`assess_all` looped over the page calling `query_vehicle` one vehicle at a time,
and each of those queried the sources one after another, over a fresh TCP and TLS
connection each time.

| Operation | Before | After | Reference (1 machine) |
|---|---|---|---|
| one vehicle | 0.23 s | 0.19 s | 0.04 s |
| 25 vehicles | 5.0 s | 0.22 s | 0.04 s |
| 100 vehicles (the UI default) | **22.0 s** | **0.30 s** | 0.11 s |
| all 990 vehicles | ~3.6 min (extrapolated) | **1.4 s** | 1.2 s |
| sweep of 400 | ~1.5 min (extrapolated) | **2.0 s** | — |

Four changes did it:

- **Batching.** A new `POST /fetch` takes every identifier a page needs and
  answers in one call. A page of 100 vehicles costs **3 remote calls** — one per
  remote agency — instead of 300.
- **Connection reuse.** One pooled keep-alive session per node, so a query does
  not pay for a TLS handshake. Over a tunnel the handshake cost more than the
  query did.
- **Parallel dispatch.** The five sources are independent, so they are queried
  concurrently. A lookup costs the slowest node, not the sum of them.
- **Fast failure.** Connect timeouts are short and a circuit breaker marks a node
  down after two consecutive failures. Previously one dead node added its full
  10-second timeout to *every* vehicle; a page of 100 would have hung for minutes.

## 5. An unreachable agency could still produce a confident verdict

Two paths led there. The linkage index fell back to a stale local `.db` when a
node failed, hiding the outage behind old data. And because the index records
which agencies hold nothing for a vehicle, a node that died *after* startup still
produced `absent` — the mediator reporting "no policy on record" from a memory of
a node that had since dropped off.

**Fixed.** A configured node owns its data; there is no silent fallback. A
recorded absence only counts as evidence while the agency is still answering,
checked with a cheap liveness probe that runs inside the parallel dispatch. A
node that is down at startup now appears as a known-but-unavailable source
instead of vanishing from the system.

Verified: with the insurance node stopped, both an insured and an uninsured
vehicle return `INSUFFICIENT_EVIDENCE` with confidence `null` and
`insurance: unavailable`, in ~215 ms rather than stalling on a timeout.

## 6. Smaller things

- `load_dotenv()` searched upward from the working directory, so starting the
  mediator from anywhere else found no node URLs and silently treated every
  remote agency as missing. It now loads `.env` from the mediator's own folder.
- The UI loaded React, Babel and Google Fonts from CDNs. They are now served from
  `static/vendor/`, so the demo does not depend on the network.
- `verify.py` looped over all 990 vehicles four times without batching. It now
  prefetches, and runs end to end against the remote nodes.
- `naive_join_count` only read local files, so the 0-vs-791 comparison silently
  excluded the remote agencies. It now reaches them.
- `manual_agency_tool.py` wrote to a local `police.db` that no longer exists once
  police is remote. It now talks to the node when one is configured.
- The node's write surface is token-gated: without a valid `X-Node-Token`,
  queries run on a read-only SQLite connection, so no query text can write —
  including forms that defeat a prefix check, such as `WITH x AS (...) DELETE`.

## 7. Found in the first real two-laptop test

Over a real Pinggy tunnel on campus wifi, the insurance node's batch lookup for
a page stalled. The mediator then fell back to asking about each vehicle
separately: **990 requests in a row**, about 355 ms each, which froze the
server for several minutes. By the time it finished the tunnel had stopped
answering, so every vehicle abstained and the Dashboard showed 0 uninsured, 0
suspicious and 1291 insufficient evidence, with nothing on screen to say why.

Reproduced here with a stand-in tunnel that stalls on large requests, then
fixed:

- **No per-vehicle fallback.** If an agency fails the page's batch, every
  vehicle on that page is reported `unavailable` at once. The outcome is the
  same abstention, reached in seconds instead of minutes.
- **Smaller batches.** A page goes out as four parallel requests of about 5 KB
  instead of one of 20 KB, and a dropped connection is retried once. In the
  stall-on-large-requests test this turns a failed page into a correct one.
- **The server no longer freezes.** Handlers ran on the event loop while making
  blocking network calls, so one slow tunnel stalled every request, including
  the Federation tab. They now run in worker threads, and the Federation tab
  probes nodes in parallel with a 4 s cap.
- **The Dashboard says why.** An orange banner names the agency that did not
  answer, and the abstention card splits vehicles from unattributed reads.

| Same stall, page of 990 vehicles | Before | After |
|---|---|---|
| Large requests stall, small ones pass | ~11 min, all abstain | **1.7 s, correct outcomes** |
| Every batch stalls | ~11 min, all abstain | **11 s, all abstain, banner shown** |
| Federation tab while a page loads over a dead tunnel | 40 s | **4 s** |
| Healthy 600 ms tunnel | 1.8 s | 1.8 s, identical outcome counts |

The tunnel stand-in adds 600 ms per request. The 11-minute figures are
extrapolated from the measured rate of 1.5 requests a second; on the real
tunnel, at 355 ms a request, it was about six minutes.

---

## What was verified

Against three nodes behind the 180 ms proxy, compared with the same mediator
running all five sources locally:

| | 1 machine | 2 nodes | 4 nodes |
|---|---|---|---|
| COMPLIANT | 412 | 412 | 412 |
| UNINSURED | 443 | 443 | 443 |
| SUSPICIOUS | 119 | 119 | 119 |
| INSUFFICIENT_EVIDENCE | 16 | 16 | 16 |

Identical, so distributing the sources changes where the work happens and nothing
about what the system concludes. `verify.py` reproduces the rest over the network:
32/32 schema matching, the 0-vs-791/945/805/179 canonicalisation comparison, the
temporal insurance example, and the three routes to abstention.

## Known limits

- A row added to an agency in an unusual spelling (the insurance register writes
  some plates in lower case) is not found until the linkage index is rebuilt.
  Rows added through a node's own dashboard use that agency's normal format and
  are found immediately.
- The free Pinggy tunnel expires after 60 minutes and gives a new URL on restart.
  Update `.env` and press **Re-read nodes and rebuild index**; no restart needed.
- Semantic schema matching is still unverified here, because this environment
  cannot reach the model host. Lexical mode scores 32/32 on this schema and is
  the default in the run scripts.
