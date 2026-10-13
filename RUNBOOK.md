# Runbook — who runs what, on which laptop

Four laptops. Yours runs the mediator and holds two sources; three teammates each
host one agency. Work through Part 1 to Part 5 in order. Part 3 is the only part
your teammates need — send them that section and their bundle.

| Laptop | Role | Holds | Runs |
|---|---|---|---|
| **Yours** | Mediator | `camera.db`, `mot.db` | `run_mediator.bat` → port 8000 |
| Teammate A | RTO node | `rto.db` (960 rows) | `START.bat` → port 8001 |
| Teammate B | Insurance node | `insurance.db` (1046 rows) | `START.bat` → port 8001 |
| Teammate C | Police node | `police.db` (188 rows) | `START.bat` → port 8001 |

Each node runs on port 8001 **on its own laptop**, so there is no clash. The
mediator reaches them by tunnel URL, never by port.

**All in one room?** Read Part 8 first: a shared phone hotspot replaces the
tunnels, and is faster and steadier than tunnels over campus wifi.

---

## Part 1 — Your laptop: set up the mediator

1. Unzip `IIA-Part-A-federated.zip` somewhere without spaces in the path if you
   can, for example `E:\IIA\`.

2. Open PowerShell in the `mediator` folder:

   ```powershell
   cd E:\IIA\IIA-Part-A-federated\mediator
   ```

3. Create your config file:

   ```powershell
   copy .env.example .env
   ```

   Leave it empty for now. With no URLs in it, every source is read locally — a
   useful fallback, and worth confirming works before you involve anyone else.

4. Start it:

   ```powershell
   .\run_mediator.bat
   ```

   First run creates `venv` and installs nine packages; it takes a minute. Wait
   for `Linkage index built: 1291 canonical marks, 990 known`.

5. Open <http://localhost:8000>. Search `DL 03 A 7538`. You should get a detail
   page with an outcome. The **Federation** tab should show all five sources as
   `this machine`.

   That is the whole system running on one laptop. Everything after this moves
   sources onto other machines without changing any code.

Leave this window running, or stop it with Ctrl+C — either is fine for now.

---

## Part 2 — Your laptop: send out the bundles

The three bundles are already built and sitting in `mediator\dist\`:

| Send this file | To | Agency |
|---|---|---|
| `node-rto.zip` | Teammate A | Regional Transport Office |
| `node-insurance.zip` | Teammate B | Insurer consortium |
| `node-police.zip` | Teammate C | Police theft and scrap register |

Send each person **their** zip plus Part 3 of this document.

> Do not ask them to generate their own data. The five databases only work
> together, and Faker produces different names, dates and plates on different
> library versions. Every bundle here carries build id `7beeee94c6c4`, and the
> Federation tab will tell you if a node shows up with a different one.

If you ever need different data, rebuild it in one place and resend **all**
bundles:

```powershell
python cluster_build.py --vehicles 1000
```

---

## Part 3 — Teammate's laptop: run your node

*(This is the section to forward. It is also in the bundle as `README-NODE.md`.)*

**You need:** Python 3, and the zip you were sent. Nothing else.

1. **Unzip it** into a folder of its own. Open `WHICH-NODE.txt` — it tells you
   which agency you are hosting and how many rows you should have.

2. **Open PowerShell in that folder** and set a write token:

   ```powershell
   $env:NODE_TOKEN = -join ((48..57)+(97..122) | Get-Random -Count 24 | % {[char]$_})
   $env:NODE_TOKEN
   ```

   Copy what it prints. You will send it to the team leader separately from the
   URL.

3. **Start the node:**

   ```powershell
   .\START.bat
   ```

   First run creates `venv` and installs four packages. Wait for
   `Uvicorn running on http://0.0.0.0:8001`.

   A **second window opens automatically** with the tunnel. If it asks for a
   password, click into it and press Enter. It prints a URL like
   `https://abcde-1-2-3-4.run.pinggy-free.link` — copy that.

   Leave **both** windows open. Closing either one takes your node offline.

4. **Check your own node before sending the URL.** Open a third PowerShell window
   in the same folder:

   ```powershell
   python smoke_test.py https://<your-url> <your-token>
   ```

   All six lines must pass, ending in `dashboard : ok`. If they do, any later
   problem is on the mediator's side, not yours.

5. **Send the team leader** the URL, and the token in a separate message.

6. **Your dashboard** is at <http://localhost:8001>. Type the token into the box
   at the top right and the badge turns green — then you can add and remove
   records in your own agency's database. The mediator sees your changes on its
   next query. That is deliberate: you own your data.

   Do not open `http://0.0.0.0:8001`. Browsers reject that address.

### If something goes wrong

| What you see | What to do |
|---|---|
| `database missing or empty` | The `.db` from your bundle is not in the folder |
| `holds only N row(s)` | Wrong database. Use the one from your bundle |
| `ssh` is not recognised | Settings → Apps → Optional features → add **OpenSSH Client** |
| Smoke test says `Remote end closed connection` | Tunnel is pointing at `localhost`. It must be `127.0.0.1` — on Windows `localhost` resolves to IPv6 and the node only listens on IPv4 |
| Port 8001 already in use | `$env:PORT="8002"`, then rerun `START.bat` |
| Campus wifi blocks the tunnel | Use a phone hotspot, or `npx localtunnel --port 8001 --local-host 127.0.0.1` |

**The free tunnel expires after 60 minutes** and gives a new URL every time it
restarts. If your URL stops working, close the tunnel window, rerun `START.bat`,
and send the new URL.

---

## Part 4 — Your laptop: connect the first node

Start with **one** teammate. Insurance is the best one to test with, because an
insurance outage changes outcomes visibly.

1. Stop the mediator if it is running (Ctrl+C).

2. Open `mediator\.env` in Notepad and add their details:

   ```
   INSURANCE_NODE_URL=https://their-url.run.pinggy-free.link
   INSURANCE_NODE_TOKEN=the-token-they-sent
   ```

   No quotes, no spaces around the `=`.

3. Start the mediator again:

   ```powershell
   .\run_mediator.bat
   ```

   In the startup output you should see:

   ```
   insurance: schema fetched from node at https://their-url...
   Linkage index built: 1291 canonical marks, 990 known, 301 unattributable
   ```

   **990 known** is the number to watch. If it drops, their node is not being
   read properly — check the warnings just above that line.

4. Open <http://localhost:8000> → **Federation** tab:

   | Source | Where | Status |
   |---|---|---|
   | rto | this machine | answering |
   | insurance | their-url... | answering |
   | police | this machine | answering |
   | camera | this machine | answering |
   | mot | this machine | answering |

   Build ids must all match. A mismatch gets a red warning banner.

That is two machines working. Confirm it before adding anyone else.

---

## Part 5 — Add the other two

Same thing. Add to `.env`:

```
RTO_NODE_URL=https://a-url.run.pinggy-free.link
RTO_NODE_TOKEN=...
POLICE_NODE_URL=https://c-url.run.pinggy-free.link
POLICE_NODE_TOKEN=...
```

Then either restart the mediator, or press **Re-read nodes and rebuild index** on
the Dashboard tab — that picks up a changed `.env` without a restart, which is
what you want when someone's tunnel expires mid-demo.

Check on the Federation tab: **3 agencies on other machines**, **2 held on this
machine**, **0 not answering**.

A token is only needed if the mediator will write to that node (the Add Vehicle
page). Reads work without one.

### Expected numbers once all four are up

| Check | Should be |
|---|---|
| Linkage index | 1291 canonical marks, 990 known, 301 unattributable |
| All Vehicles | COMPLIANT 412, UNINSURED 443, SUSPICIOUS 119, INSUFFICIENT_EVIDENCE 16 |
| Schema Mapping | 32 of 32 attributes mapped |
| 100-vehicle page | under a second |

If the outcome counts are far off, one node is holding different data. Check the
build ids on the Federation tab.

---

## Part 6 — Demo day

**Ten minutes before your slot**, in this order:

1. Each teammate starts their node and tunnel, runs `smoke_test.py` against their
   URL, and sends you the new URL.
2. You paste all three into `.env`.
3. You start the mediator and check the Federation tab shows **0 not answering**.
4. Search one plate to warm it up.

Tunnels expire after an hour, so do not set them up long in advance.

**The four moves, about four minutes:**

1. **Federation tab.** Three agencies on three laptops, with live latencies and
   row counts. This is rubric items 6 and 7 shown rather than claimed.

2. **Search the same vehicle three ways** — `DL 03 A 7538`, `dl-03-a-7538`,
   `DL03A7538`. On the detail page, the *Identity resolution* panel lists the raw
   value each machine actually stores: hyphenated at the RTO, spaced at the
   insurer, compact at the police, padded in the camera feed. No two agencies
   write it the same way, and a plain SQL join across them recovers nothing.

3. **Pull a plug.** Have the insurance teammate close their node window. Query a
   vehicle: the outcome becomes `INSUFFICIENT_EVIDENCE` with confidence withheld,
   and insurance reads `unavailable`. Say the line out loud — *an agency we
   cannot reach is not evidence that the vehicle is uninsured*. Have them restart
   and query again. This is the strongest single moment in the demo.

4. **Source autonomy.** On the police teammate's own dashboard, add a vehicle to
   the theft register. Query that plate in the mediator: `SUSPICIOUS`, no restart,
   no sync. The agency changed its own data and the mediator found out by asking.

**Browser-free fallback**, if the projector or the UI misbehaves:

```powershell
python verify.py
```

That prints the whole evidence set: schema matching, the join comparison, the
temporal insurance example, and the three routes to abstention.

**If a node dies mid-demo**, do not panic and do not restart anything. Show the
Federation tab marking it down, and query a vehicle to show the abstention. A
system that declines to answer when a source is missing is the point of the
project, not a failure of it.

---

## Part 7 — Troubleshooting on your side

| Symptom | Cause and fix |
|---|---|
| A source shows `not answering` | Their node or tunnel window is closed, or the tunnel expired. Get a fresh URL, update `.env`, press **Re-read nodes and rebuild index** |
| Red build-id banner | Someone is running data from a different generation run. Resend all bundles from `dist\` |
| `known_marks` well below 990 | A node was unreachable while the index was built. Fix the URL, then re-read |
| Every vehicle looks `UNINSURED` | The insurance node is reachable but holds the wrong database. Have them check `WHICH-NODE.txt` against their `/health` row count |
| Startup says `node configured but unreachable during discovery` | That node was down when you started. It stays listed as unavailable; fix it and re-read |
| Mediator starts but finds no nodes | `.env` is in the wrong folder. It belongs next to `main.py` |
| Federation tab stuck on *Checking each node…* | Fixed in the current build: it answers within 4 s and names any node that is down. If one is down, that tunnel is the problem: have the teammate rerun `smoke_test.py` |
| Startup says `969 known` instead of 990 | Insurance was not read at startup. Fix the URL, then press **Re-read nodes and rebuild index** |
| Dashboard shows 0 uninsured, 0 suspicious, everything *insufficient evidence* | An agency stopped answering while the page was assessed, so every vehicle abstained. The orange banner names the agency. Fix its tunnel, then press **Reload** |
| Everything feels slow | Check the `avg` column on the Federation tab. Above ~800 ms means their tunnel is the bottleneck; a shared hotspot is usually faster than campus wifi |

**Changing a tunnel URL** never needs a mediator restart — edit `.env`, press
**Re-read nodes and rebuild index**, done in a few seconds.

---

## Part 8 — Same room: use a phone hotspot instead of tunnels

If everyone is physically together, a tunnel is the slowest and least reliable
way to connect. On campus wifi each request leaves the college, goes to Pinggy's
server and comes back in; a free tunnel also expires after an hour. Put every
laptop on **one phone hotspot** and connect directly instead. It is faster, it
does not expire, and the faculty requirement still holds: each agency's data is
on its own laptop and is queried over the network.

**Each teammate:**

1. Join the hotspot. An Android hotspot is the safe choice.
2. Allow port 8001 through Windows Firewall, once, in an **Administrator**
   PowerShell:

   ```powershell
   New-NetFirewallRule -DisplayName "IIA node 8001" -Direction Inbound -Protocol TCP -LocalPort 8001 -Action Allow
   ```

3. Start the node as usual with `.\START.bat`. You can close the tunnel window.
4. Run `ipconfig` and find **IPv4 Address** under *Wireless LAN adapter Wi-Fi*,
   for example `192.168.43.57`. Send that to the team leader.

**You:**

1. Join the same hotspot.
2. Open `http://192.168.43.57:8001/health` in your browser. You should see JSON
   with the row count. If it does not load, the firewall rule is missing or the
   hotspot keeps devices apart; try another phone.
3. Put it in `.env` with `http`, not `https`:

   ```
   INSURANCE_NODE_URL=http://192.168.43.57:8001
   INSURANCE_NODE_TOKEN=their-token
   ```

4. Press **Re-read nodes and rebuild index**, or restart the mediator.

The IP can change if someone leaves and rejoins the hotspot, so check it again
before the demo. To remove the firewall rule afterwards:
`Remove-NetFirewallRule -DisplayName "IIA node 8001"`.
