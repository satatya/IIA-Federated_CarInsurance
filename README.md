# IIA Project, Part C (Phase 3): context across databases, and documents

**CSE656 Information Integration and Application, Group 4.**

Part A federated five agency databases on four laptops behind one GAV
mediator. Part B matched noisy plates to vehicles and cleansed the stored data.
Phase 3 adds what the professor asked for after Part B:

- **Several related tables per database.** Each agency now holds its
  entities across 5 to 8 tables joined by foreign key to primary key (owners,
  ownership history and loans at the RTO; policyholders, receipts, claims and
  surveyors at the insurer; FIRs, their vehicles and parties, and traffic
  challans, pending and paid, at the police; camera units, captures and alerts;
  PUC and fitness inspections and certificates at the MoT).
- **The databases answer the query themselves.** The mediator no longer pulls
  rows. It sends each node a small sub-query; the node runs it on its own
  database, walks its own foreign keys to discover the context around the
  answer, and returns only the related rows and the keys in them. Keys found in
  one database (the FIR number on a claim, the other vehicle in an accident,
  the owner's phone) carry the search to the others, round by round.
- **The context searches the unstructured data.** FIR narratives and scanned
  FIR copies, claim and surveyor notes, plate photos, e-challan notices, RTO
  transfer papers, PUC slips, camera evidence frames, and news and social
  posts. Each node searches its own documents; the mediator verifies the top
  candidates against the context and integrates them into one timeline.

| Rubric item (marks) | Show it on | Code | Evidence |
|---|---|---|---|
| **1. Each database has 4-5+ tables, joined by FK-PK** (2) | **Linked Schema** page | `mediator/phase3/schema.py`, `expand.py` | `mediator/phase3/EVALUATION.md` table 1 |
| **2. Context discovered across databases on different machines; the (sub)query is federated; each database discovers its own context; the context stays related to the query** (3) | **Context Search** page, tab *How it was federated* | `mediator/node_template/context_engine.py`, `mediator/phase3/federation.py` | tables 2, 3 and 7 |
| **3. The query context searches the unstructured data, which is integrated** (3) | **Context Search** page, tabs *Documents* and *Answer* | `mediator/node_template/doc_index.py`, `mediator/phase3/corpus.py`, `documents.py` | table 4 |
| **4. The prompts, the generated code and our changes** (2) | the Claude chat history, and `git log` | every commit since `generated(17)` | [`PHASE3_REPORT.md`](PHASE3_REPORT.md) section 8 |
| The instructor's checks | `python rehearse.py` | `mediator/rehearse.py` | 32 of 32 checks, Part B's and Phase 3's |

The written justification is [`PHASE3_REPORT.md`](PHASE3_REPORT.md). Part B's
is [`PARTB_REPORT.md`](PARTB_REPORT.md); Part A's documents are in
[`docs/part-a/`](docs/part-a/).

---

## Phase 3: what changes for each of us

- **Mediator laptop.** Unzip the new project zip and run
  `mediator\run_mediator.bat` as before. The mediator now also starts three
  node processes of its own, for the camera network, the MoT and the web
  corpus (ports 8101 to 8103 on this laptop), and queries them over HTTP
  exactly like the teammates' nodes. Any agency with no URL in `.env` gets a
  local node process too, so a practice run with no teammates works.
- **Teammates.** Each of you needs your **new** zip from `mediator\dist\`: the
  database gained its Phase 3 tables, `docs\` holds your agency's documents,
  and the node code gained `/context` and `/search`. Unzip it into a fresh
  folder and start it **exactly as before** (section 2). Nothing new to
  install. `WHICH-NODE.txt` lists your tables and the expansion id
  `f58138a98284`, which the mediator's **Linked Schema** page shows for every
  node.
- A node still on the Part B bundle shows on the **Linked Schema** page with
  "this node runs the Part B bundle". Part A and Part B keep working against
  it; Phase 3 needs the new bundle.

## Phase 3: the demo, rubric item by rubric item

Do this before Part B's cleansing (sections 4 and 5), on freshly reset data.

### Rubric 1: tables joined by FK-PK (Linked Schema)

1. The top table lists the six nodes: where each runs (three on the
   teammates' laptops, three on this one), reachable or not, tables, rows,
   documents and FK-PK edges.
2. Click **Police**. Eight tables. The edge list shows the declared foreign
   keys and one marked **discovered**: `theft_and_scrap_register.case_ref ->
   fir.fir_no`. The Part A register was never rebuilt, so nothing declares that
   link; the node finds it in its own data, because every case number in the
   register occurs among the FIR numbers (an inclusion dependency). Click
   **Camera** for a second one: `anpr_read.gantry_location -> gantry.gantry_name`.
3. The table cards show each table's role, read off the schema: a **link**
   table (two foreign keys out, such as `fir_party`) is passed through without
   counting a hop; a **lookup** table (`traffic_offence`, `rto_office`) is
   reported but never walked through, because two vehicles registered at the
   same office are not related by that.
4. On a teammate's laptop, the dashboard's **table** menu shows the same
   tables in their own database.

### Rubric 2: context discovery with pushdown (Context Search)

Click the example questions under the box; each was chosen from the data so
that it has an answer. For each, the *Answer* tab shows the vehicles and
people (resolved across agencies), the findings, and the timeline; the *How it
was federated* tab shows how it was obtained.

1. **Everything about DL 64 SWV 3327** (the first example).
   - *How it was federated*: three rounds. Round 1 sends the plate to the five
     agency nodes. Each node runs its own SQL (the last card shows the
     statements one node ran, parameters bound) and walks its own foreign
     keys. Round 2 sends what round 1 found to the nodes that had not seen it:
     the FIR number the insurer typed its own way, the other vehicle in the
     accident, the owners' phones. Round 3 follows the other vehicle.
   - The stat cards: about 80 rows shipped out of 21,587 held. "Rows examined"
     is what each node's own SQL touched; only "rows returned" crossed the
     network.
   - *Answer*: two vehicles (the plate and the other vehicle in its accident),
     their owners matched across RTO, insurer and police even where the
     police wrote the name differently, and a finding such as "Claim
     CLM-... is FIR FIR/2026/2343 (rule F2)".
   - *Context rows*: every row with its score, round, hop and the edge it was
     reached through. The score falls with every hop and every round: this is
     what keeps the context related to the question.
2. **Stolen Grand i10 Nios cars seen on cameras after the theft.** No key at
   all. *How it was federated*, card *Selection*: the police and the RTO
   first estimate how many rows match (nothing shipped); the RTO's 31 Grand
   i10 Nios run first, and their plates restrict the police's search (a
   semi-join): 5 stolen. The condition "after the theft" joins two sources
   (police FIR dates, camera reads); the *Answer* tab marks the 4 that meet
   it, with findings like "seen 2 times by cameras after it was reported
   stolen".
3. **Pending challans of stolen vehicles.** The same plan, on challans: 51
   rows shipped where shipping every match of both conditions would be 323.
4. **Hit and run near NH-48 Gurugram toll plaza in December 2025.** The FIR
   names no offending vehicle, only a witness's partial number. The mediator
   asks the camera node for the reads at that gantry in the 90 minutes after
   the accident (context found through time and place, not a key), matches
   the partial number against them, and follows the plate it fits to its
   owner. Finding: "Camera read 567 ... shows DL2GXA9569, which fits."
5. **Accidents on Ring Road with insurance claims**, **Who owned the vehicles
   in FIR/...**, **Pending challans of <name>**: an FIR number, or a name
   matched at each node and then resolved across agencies.

### Rubric 3: the documents (Context Search, tab Documents)

1. *Searched at the nodes*: every node searched its own documents with the
   context (keys: plates, FIR, claim and challan numbers, phones; words: the
   people's names, the model, the place), reading the rarest terms first. The
   query line under the table shows exactly what was sent.
2. *Verified and integrated*: each document comes with why it was accepted
   ("names DL64SWV3327 exactly", "cites claim CLM-...", "partial plate 'DL 2
   G** 95**' fits DL2GXA9569") and with the facts it states against the
   databases (agrees, contradicts, new). Click a title: the document opens; a
   scanned FIR or claim form shows the PDF and the text the OCR read from it.
   A news report that printed no plate is attached by what it describes: ask
   **Everything about UP 8 TJF 2343** and the accident report shows "no
   plate, but a Harrier at Habitat Centre, 2 day(s) from: Rash driving causing
   hurt (FIR/2026/6853)".
3. *Ranked by a node but not verified*: what a node returned that the
   context does not support, kept apart.

### Rules (RDR) page: how the question is read

The question is tagged by a Ripple Down Rules tree; hover a word to see the
rules it passed through. Type `is it fine if my challan was paid?`: "fine" is
tagged as a traffic fine. Click that word: the form below fills itself in to
add an exception where the walk ended, with this question as the cornerstone
case. Add it and tag again: now "fine" is an ordinary word, and "pending
fines of stolen cars" still asks about challans.

### Phase 3 Results page

Every number from `python -m phase3.evaluate`: context precision and recall
for 60 seed vehicles (97% and 98%, against 9% precision with relevance control
switched off), the selection plans, document ranking (P@5, MRR, nDCG), person
matching across agencies, the RDR rules, and a police database with a million
challans, where `/context` takes about a millisecond and returns 8 rows.

---

## Who runs what

| Laptop | Runs | Holds | Port |
|---|---|---|---|
| **Lucifer** (mediator) | `mediator\run_mediator.bat` | `camera.db`, `mot.db`, the web corpus | 8000 (and 8101-8103 for its own nodes) |
| Teammate | RTO node (`node-rto.zip`) | `rto.db`, 972 vehicles, 7 tables | 8001 on that laptop |
| **Aaditya** | Insurance node (`node-insurance.zip`) | `insurance.db`, 1063 policies, 7 tables | 8001 on that laptop |
| Teammate | Police node (`node-police.zip`) | `police.db`, 179 register records, 8 tables | 8001 on that laptop |

Every database comes from one build, id **`bc258a9566d8`**. Every node shows
that id on its dashboard and on the mediator's **Federation** tab.

> The Part A bundles hold different data (build `7beeee94c6c4`). Every
> teammate must use the new zip from `mediator\dist\`. It also adds an
> **Edit** button to the node dashboard.

---

## 1. Mediator laptop: first run, everything local (15 minutes)

You need Python 3.10 to 3.13. Unzip the project zip (`IIA-Part-C.zip`) somewhere short
such as `E:\IIA\`. Windows' "Extract All" adds a folder named after the zip;
any location works as long as you `cd` into `IIA-Part-B\mediator`.

```powershell
cd E:\IIA\IIA-Part-B\mediator
copy .env.example .env          # leave it empty for now: all sources local
.\run_mediator.bat
```

- The first run creates `venv` and installs the requirements, a few minutes.
  It also installs the OCR engine (`requirements-ocr.txt`, the largest
  download). If that install fails, everything except reading images still
  works.
- Wait for `Linkage index built: 1202 canonical marks, 1042 known, 160
  unattributable`, then open <http://localhost:8000>.
- The Part B pages are the purple tabs. On first load the matcher takes
  about 20 seconds to resolve all 2043 camera reads; the **Data Quality**
  page shows a spinner meanwhile.

**Then run the dress rehearsal** in a second PowerShell window. Stop the
mediator first, or leave it running: the rehearsal uses its own ports.

```powershell
cd E:\IIA\IIA-Part-B\mediator
venv\Scripts\activate
python rehearse.py
```

`rehearse.py` builds the real federated setup on your laptop and runs every
check the instructor can ask for:

- it unzips the three node bundles into a temporary folder;
- it starts each node on its own port with its own write token;
- it starts a copy of the mediator pointed at the nodes through `.env`;
- it prints PASS or FAIL for each check, with the evidence.

Nothing in your folder changes. It takes two to four minutes and must end
with `32 of 32 checks passed` (10 of them Phase 3's). `python rehearse.py
--keep` leaves that cluster running so you can click through it.

---

## 2. Teammates: run your node (5 minutes)

Lucifer sends each of you **your** zip from `mediator\dist\`.

1. Unzip it into a folder of its own. `WHICH-NODE.txt` names your agency and
   the build id.
2. In PowerShell, in that folder, set a write token:

   ```powershell
   $env:NODE_TOKEN = -join ((48..57)+(97..122) | Get-Random -Count 24 | % {[char]$_})
   $env:NODE_TOKEN          # copy this; send it to Lucifer separately from the URL
   .\START.bat
   ```

3. **Tunnel** (different places): a second window opens with a Pinggy tunnel.
   If it asks for a password, press Enter, then copy the `https://...` URL it
   prints. Free tunnels expire after 60 minutes, so start them just before
   the evaluation. **Same room**: use the hotspot setup below instead.
4. Check your node from a third window, then send Lucifer the URL and the
   token:

   ```powershell
   python smoke_test.py https://YOUR-URL YOUR-TOKEN
   ```

5. Your dashboard is at <http://localhost:8001>. Type the token into the box
   at the top right. The badge turns green, and then you can **Add**,
   **Edit** and **Remove** records in your own database. The mediator sees
   every change within two seconds, with no restart. The instructor may ask
   you to do exactly this.

**Same room, one phone hotspot.** This is faster than tunnels and never
expires.

1. Everyone joins the hotspot.
2. Each teammate allows the port once, in an **Administrator** PowerShell:

   ```powershell
   New-NetFirewallRule -DisplayName "IIA node 8001" -Direction Inbound -Protocol TCP -LocalPort 8001 -Action Allow
   ```

3. Each teammate starts the node with `$env:TUNNEL="0"; .\START.bat`.
4. Each teammate sends their **IPv4 Address** from `ipconfig`, for example
   `http://192.168.43.57:8001`.

---

## 3. Mediator laptop: connect the nodes

Put the URLs and tokens in `mediator\.env`, with no quotes and no spaces
around `=`:

```
RTO_NODE_URL=https://aaaa.run.pinggy-free.link
RTO_NODE_TOKEN=...
INSURANCE_NODE_URL=http://192.168.43.57:8001
INSURANCE_NODE_TOKEN=...
POLICE_NODE_URL=https://cccc.run.pinggy-free.link
POLICE_NODE_TOKEN=...
```

**The tokens matter in Part B.** Cleansing writes its fixes back to the
agency that holds the record. Without a node's token, fixes to that node
fail with "this mediator has no write token for it (set
INSURANCE_NODE_TOKEN in .env)".

To apply a changed `.env`, restart the mediator or press **Re-read nodes and
rebuild index** on the Dashboard. Then open the **Federation** tab. It should
show three sources on other machines, none unreachable, and one build id.

---

## 4. Part B demo, rubric item by rubric item

Do rubric 1 before applying any fix. Cleansing corrects read 65, after which
`DL06EC1968` no longer appears in the camera data.

### Rubric 1: approximate matching (Plate Match, then Algorithm)

1. **A noisy typed plate.** Type `DL06EC1968` (camera read 65 recorded this;
   the vehicle is `DL06FC1968`) and press **Find matching vehicles**.
   - Result: **REVIEW**. `DL06FC1968` ranks first at about 33%, but "none of
     these" is 65%: `DL06EC1968` is itself a valid plate, so the string alone
     cannot tell.
   - Each candidate shows its evidence: the OCR edit `F->E`, colour, model
     and body type.
2. **Context cleanses it.** Choose what the camera saw (`WHITE`, `Honda`,
   `Activa 6G`) and search again: `DL06FC1968` at 98% (97.98%), "none of
   these" 2%. That is still **REVIEW**, by a hair: **AUTO** needs 98%. Add the
   type the register gives it, `Motorcycle`: **AUTO**, `DL06FC1968` at 99%.
3. **A scanned image.** Switch to **Scanned image**, type `65` next to "or the
   image of camera read", press **Load**, then **Find matching vehicles**.
   - You see seven OCR passes over the image, then the hypotheses after the
     plate grammar repairs them: DL06EC1968 56%, DL06FC1968 44%.
   - Result: **AUTO**, `DL06FC1968` at 100%.
   - You can also upload any photo instead: **Choose File**.
4. **Vice versa.** Press **Reads** on `DL06FC1968`. It lists every camera read
   that may show it (read 65, recorded `DL06EC1968`, P = 1.00), and every
   agency record naming it (insurance `POL-00000016` written `dl 06 fc 1968`,
   and the police record).
5. **Near-twins.** `DL9PL0472` (white Tata Tiago) and `DL9PL8472` (silver Honda
   Amaze) differ in one character. Type `DL9PL472`, with the character that
   separates them gone.
   - Plate alone: the two score 6% and 5%, a coin flip.
   - With `WHITE / Tata / Tiago`: `DL9PL0472` at 78%.
   - With `SILVER / Honda / Amaze`: the order flips, `DL9PL8472` first.
6. **Garbage.** `XX99ZZ9999` or `POLICE` gives **ABSTAIN**, "none of these"
   at 100%.
7. **Justify it on the Algorithm page.**
   - Table 1 runs each lecture measure alone. The learned noisy channel
     ranks the true vehicle first for 99.5% of misread plates; the best
     classic measure, TF-IDF, for 98.4%.
   - Table 2 compares seven ways of combining the evidence on the same 4000
     reads, each with a 95% interval against the final model.
   - Then the stress tests, the decision bands, and the final model's three
     wrong attributions with the reason for each. See
     [`PARTB_REPORT.md`](PARTB_REPORT.md) section 3 for what to say.

### Rubric 2: cleansing (Data Quality)

1. The first scan shows about **1,030 anomalies** (1,030 on 18 Nov). The
   count rises by a few each day: A6 flags policies still labelled Active
   after their cover ended, judged against today's date.
   - About 1,086 can be fixed automatically, 28 need a person;
   - 121 are findings, facts about the world rather than errors (a vehicle
     no register holds, for example);
   - the chips count them by code A1-A9.

   Open a few cards:
   - **A1 misread**: the stored camera image, the recorded string, the
     vehicle it is, and why.
   - **A3 clone** on `DL1UA8030`: a white Kia Seltos, also seen as a black
     SUV in Mumbai 70 minutes after Delhi, at an implied 980 km/h.
   - **A4**: an insurance policy whose plate is mistyped.
   - **A8**: a policyholder's name written differently from the register.
2. **Apply all automatic fixes.** Fixes go to the agency that holds each
   record, on the teammates' laptops. The re-scan shows 28 reviews.
3. Decide the reviews one by one, or press **Accept every highlighted
   suggestion**. The highlighted option is the engine's recommendation: a
   vehicle only when it is more likely right than wrong, otherwise the
   change that changes least.
4. **Scan again: 0 anomalies.** 45 findings remain, as they should: policies
   and police records of vehicles the RTO never registered.
5. **Audit log**: every change, with who decided it and the evidence. Press
   **Undo** on one. The change is reverted on the node, and the next scan
   proposes it again.
6. Part A's answers improve:
   - vehicles it could only call INSUFFICIENT_EVIDENCE go from **71 to 14**
     (12 of the 14 are our sample-photo vehicles, which no insurer or police
     record holds);
   - camera marks it could not attribute go from **160 to 27**.

   Show the Dashboard and **Unattributed** tabs before and after.

### Rubric 3: vibe coding

The Vibe Coding tab is hidden in Phase 3; we show the Claude chat history
instead. The record below is still in the repository. Each step has:

- the prompt we gave the assistant;
- the generated code, committed unchanged as `generated(NN)` (a verbatim copy
  is in `vibe/generated/`);
- every change we made after testing, as a `reviewed(NN)` commit whose
  message says what testing showed;
- a diff from the generated code to the code that runs now.

From a terminal, the record is in `git log --oneline` and in
`vibe/CHANGES.md`.

---

## 5. The instructor's insert / delete / modify checks

Every change below is visible within two seconds, with no restart, wherever it
was made.

| The instructor asks | Where | What happens |
|---|---|---|
| Insert a noisy camera read | **Camera Reads**: type e.g. `DL1UAB030` with `WHITE / Kia / Seltos`, press **Insert read** | Data Quality: A1, AUTO, recorded `DL1UAB030` becomes `DL1UA8030`, P = 1.00 |
| Insert a read from an image | **Camera Reads**, **Image**: upload a photo | The OCR reads it, and the read is matched like any other |
| Modify a read | **Camera Reads**, **Edit** (e.g. change the plate or colour), Save | Re-resolved from its stored image and the new context. Data Quality proposes the fix |
| Delete a read | **Camera Reads**, **Delete** | Gone from the vehicle's sightings and from the reverse lookup |
| Insert a mistyped policy | **Insurance dashboard**, **Add record**: e.g. policy_ref `POL-99000001`, plate `DL 10 S 4259`, name `Vihaan Chaudhry`, chassis `MA3KXERKVF8JYSAFQ`, dates, `Active` | Data Quality: A4, AUTO, becomes `DL 01 S 4259` (plate swap, chassis matches, owner matches). Apply: the node row changes |
| Modify a register entry | **RTO dashboard**, **Edit**: e.g. change `DL-02-FT-5907`'s colour `TITAN GREY` to `BRIGHT YELLOW` | Data Quality: A3, "3 camera sightings saw it GREY", AUTO back to GREY |
| Delete a registered vehicle | **RTO dashboard**, **Remove** a vehicle cleansing has attributed reads to | Its plate stops resolving. The reads that named it are re-examined and become "unregistered vehicle" |
| Remove a vehicle, match its photo, add it back | Our sample-photo vehicles are registered. **RTO dashboard**, **Remove** `TN-87-C-5106`. Plate Match: upload its photo. Then **Add record** `TN-87-C-5106`, HYUNDAI, I20 ASTA, STARRY NIGHT BLUE, and match again | **ABSTAIN** while it is removed (no registered vehicle fits); **AUTO** once it is back |
| Stop a node | Close the insurance node's window | Part A: INSUFFICIENT_EVIDENCE, "an unreachable insurer is not evidence". Data Quality: "insurance is unreachable, so its records were not checked", nothing proposed from stale data. Restart the node and it recovers |
| Undo a fix | **Data Quality**, **Audit log**, **Undo** | Reverted on the node it was written to |

---

## 6. After a practice run: reset

Cleansing changes the data, and is meant to. To start again from the built
data:

1. On the mediator laptop, stop the mediator, then run:

   ```powershell
   python reset_demo.py
   ```

   This restores `camera.db` and `mot.db` from `pristine\`, clears the audit
   log, removes uploaded frames, and restores the local copies of the node
   databases.
2. Each teammate stops their node, copies the `.db` out of their bundle zip
   again, and starts it.

---

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| A source shows "not answering" | Its node window or tunnel was closed, or the tunnel expired. Get the new URL, edit `.env`, press **Re-read nodes and rebuild index** |
| Red build-id banner on Federation | Someone runs an old bundle. Resend the zips from `mediator\dist\` |
| A fix fails with "set X_NODE_TOKEN" | That node's token is missing from `.env`, or wrong (`python smoke_test.py URL TOKEN` on their laptop says which) |
| Image search says the OCR is not installed | `venv\Scripts\activate`, then `pip install -r requirements-ocr.txt` |
| A teammate's dashboard Edit or Remove is greyed out | Type the token into the box at the top right of their dashboard |
| The Data Quality page spins for 20 s after start | Right after start-up the mediator resolves every camera read once, in the background (about 20 s; longer on a busy laptop). Data Quality and a vehicle's **Reads** wait for it; the Dashboard, Plate Match and the Phase 3 pages do not, because the warm-up steps aside while they are served. Later scans take under a second |
| The Dashboard says an agency "did not answer while this page was assessed", but Federation shows it answering | That agency's tunnel stalled during this one page's batch lookup. The mediator retries a stalled batch once, with more patience, and the page asks once more before showing the warning; if it still appears, press **Reload**. For a slow tunnel, add `NODE_READ_TIMEOUT=20` to `.env` and restart |
| The hotspot address does not load | Add the firewall rule above, then check `http://THEIR-IP:8001/health` in a browser |

The Part A troubleshooting table is in
[`docs/part-a/RUNBOOK.md`](docs/part-a/RUNBOOK.md); all of it still applies.

---

## 8. Rebuilding and retraining (not needed for the demo)

The data, the trained models and the evaluation reports are all included.

```powershell
python -m phase3.build                   # Phase 3 tables + documents + bundles from the built data (~2 min)
python -m phase3.build --bundles-only    # re-zip dist\ after a change to the node code
python -m phase3.evaluate                # Phase 3 evaluation -> phase3\evaluation.json, EVALUATION.md (~1 min)
pip install -r requirements-train.txt
python cluster_build.py                  # new data, new build id: resend every bundle (~15 min)
python cluster_build.py --match-only --skip-train   # re-render only the matcher's 4000 captures
python cluster_build.py --bundles-only   # re-zip dist\ after a change to the node code
python -m matching.train --jobs 2        # 5-fold cross-validation, writes models\ (~10 min)
python -m cleansing.evaluate             # cleansing against the ground truth (~1 min)
python vibe\tools\export_manifest.py     # refresh the Vibe Coding page after new commits (from the repo root)
```

---

## Repository map

```
mediator/                  the mediator (Lucifer's laptop)
  main.py                  API: /api/v1 (Part A), /api/v2 (Part B), /api/v3 (Phase 3)
  phase3/                  Phase 3: schema, expansion, corpus, RDR, questions, federation,
                           entity matching, documents, evaluation (EVALUATION.md)
  node_template/           the node: node_api.py, context_engine.py (pushdown), doc_index.py (documents)
  phase3_docs/             the camera, MoT and web documents (the agencies' own ship in their zips)
  partb.py                 Part B in the running mediator: freshness, matching, camera reads
  matching/                plate grammar, OCR, measures, noisy channel, index, context, scorer, training
  cleansing/               cleansing engine (detectors A1-A9), audit log, evaluation
  source_gateway.py        reads and writes each source, local file or remote node
  rehearse.py              the dress rehearsal (section 1)
  reset_demo.py            back to the built data (section 6)
  models/                  trained models, EVALUATION.md, CLEANSING.md
  static/                  the UI (React, vendored: no internet needed)
  dist/                    one zip per teammate's node
node/                      the node code, standalone
vibe/                      prompts, generated snapshots, CHANGES.md (Part B rubric 3, Phase 3 rubric 4)
docs/part-a/               Part A's README, runbook and report
PARTB_REPORT.md            Part B's written justification
PHASE3_REPORT.md           Phase 3's written justification
```
