# IIA Part A — federated build

Five agency databases, each on its own machine, queried live by one mediator.
Nothing is copied into the mediator: it discovers each agency's schema over the
network, resolves identity across their differing plate formats, and sends every
query out to whichever agencies can answer it.

The data is already built and split. You can run the two-machine test in about
five minutes.

---

## Start here: two machines

**On your laptop**

```powershell
cd mediator
copy .env.example .env
```

**On your teammate's laptop**

Send them `mediator/dist/node-insurance.zip`. They unzip it and run:

```powershell
$env:NODE_TOKEN = -join ((48..57)+(97..122) | Get-Random -Count 24 | % {[char]$_})
$env:NODE_TOKEN          # they copy this and send it to you separately
.\START.bat
```

A tunnel window opens. They copy the `https://...pinggy-free.link` URL, check it
with `python smoke_test.py https://<url> <token>`, and send you the URL.

**Back on your laptop**

Put their URL in `.env`:

```
INSURANCE_NODE_URL=https://their-url.run.pinggy-free.link
INSURANCE_NODE_TOKEN=the-token-they-sent
```

Then:

```powershell
.\run_mediator.bat
```

Open <http://localhost:8000> and go to the **Federation** tab. Insurance should
read `remote` and `answering`, with its latency and row count. Everything else
reads `this machine`.

That is the whole system working across two machines. The remaining three nodes
are the same steps with `node-rto.zip` and `node-police.zip`.

---

## Adding the other nodes

Send `node-rto.zip` and `node-police.zip` to the other two teammates, add their
URLs to `.env`, and either restart the mediator or press
**Re-read nodes and rebuild index** on the dashboard.

The `.env` file is the only switch. A source with a URL is fetched from that
machine; a source without one is read from its `.db` file in `mediator/`. The
rest of the system does not care where a source sits — which is why you can test
with one node and finish with three without changing any code.

---

## Rebuilding the data

Only if you want different data. It must be done in one place, because the five
databases are only meaningful together:

```powershell
cd mediator
python cluster_build.py --vehicles 1000
```

This generates all five sources, stamps them with one build id, and writes fresh
bundles into `dist/`. Send each teammate their new bundle — all of them, not just
the one that changed.

**Do not generate on each laptop.** Faker's output varies between library
versions, so two machines running the same seeded script produce different owners,
dates and plates. The joins then quietly collapse and vehicles get reported as
unregistered because the register on the other laptop never heard of them. Every
node reports its build id on `/health`, and the Federation tab flags a mismatch.

---

## Demo in four moves

1. **Federation tab** — three agencies on other machines, with live latencies.
   Rubric items 6 and 7, visible rather than asserted.
2. **Search a plate in any format** — `DL 03 A 7538`, `dl-03-a-7538`,
   `DL03A7538`. The detail page's *Identity resolution* panel shows the raw
   value each machine actually stores. No two agencies write it the same way.
3. **Pull a node's plug.** Have a teammate close their node window, then query a
   vehicle. The outcome becomes `INSUFFICIENT_EVIDENCE` with confidence
   withheld, not `UNINSURED`. An agency we cannot reach is not evidence that the
   vehicle is uninsured. Have them restart it and query again.
4. **Source autonomy.** On the police node's own dashboard, add a vehicle to the
   theft register. Query it in the mediator: it comes back `SUSPICIOUS`, with no
   restart and no sync. The agency changed its own data and the mediator found
   out by asking.

For 3, `python verify.py` prints the whole evidence set non-interactively if you
would rather not click through it.

---

## What is in here

| Path | What it is |
|---|---|
| `mediator/` | Runs on your laptop: the GAV mediator, the web UI, the cluster builder |
| `mediator/dist/node-*.zip` | One bundle per teammate, data included |
| `mediator/node_template/` | What `cluster_build.py` packs into each bundle |
| `mediator/*.db` | The sources this machine holds. A source with a URL in `.env` is fetched instead |
| `WHAT-CHANGED.md` | The faults found in the previous build and what was done about them |

`project_report.md` is the Part A report, carried over unchanged.
