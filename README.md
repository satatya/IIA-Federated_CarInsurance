# IIA Project, Part B: data integration under uncertainty

**CSE656 Information Integration and Application, Group 4.**

Part A federated five agency databases on four laptops behind one GAV
mediator. Part B adds the case where the data is noisy. The ANPR camera
misreads plates, and agencies mistype them. Each record must still be
matched to the right vehicle, with a probability, and the stored data
cleansed using the image and the context around each record (colour,
make, model, owner, chassis, journey times).

| Rubric item | Show it on | Code | Evidence |
|---|---|---|---|
| **1. Match a scanned or noisy plate to every close vehicle, and vice versa; justify the algorithm** (5) | **Plate Match** page, then **Algorithm** page | `mediator/matching/` | `mediator/models/EVALUATION.md` |
| **2. Cleanse the recorded data against the image and the context, to zero anomalies** (5) | **Data Quality** page | `mediator/cleansing/` | `mediator/models/CLEANSING.md` |
| **3. Prompts, generated code, and the changes we made** (5) | **Vibe Coding** page | `vibe/` | `vibe/CHANGES.md`, `git log` |
| The instructor inserts, deletes and modifies records | **Camera Reads** page and each node's dashboard | `mediator/partb.py` | `python rehearse.py`: 22 of 22 checks |

The written justification is [`PARTB_REPORT.md`](PARTB_REPORT.md). The Part A
documents are in [`docs/part-a/`](docs/part-a/).

---

## Who runs what

| Laptop | Runs | Holds | Port |
|---|---|---|---|
| **Lucifer** (mediator) | `mediator\run_mediator.bat` | `camera.db`, `mot.db` | 8000 |
| Teammate | RTO node (`node-rto.zip`) | `rto.db`, 960 vehicles | 8001 on that laptop |
| **Aaditya** | Insurance node (`node-insurance.zip`) | `insurance.db`, 1063 policies | 8001 on that laptop |
| Teammate | Police node (`node-police.zip`) | `police.db`, 179 records | 8001 on that laptop |

Every database comes from one build, id **`bc258a9566d8`**. Every node shows
that id on its dashboard and on the mediator's **Federation** tab.

> The Part A bundles hold different data (build `7beeee94c6c4`). Every
> teammate must use the new zip from `mediator\dist\`. It also adds an
> **Edit** button to the node dashboard.

---

## 1. Mediator laptop: first run, everything local (15 minutes)

You need Python 3.10 to 3.13. Unzip `IIA-Part-B-federated.zip` somewhere short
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
- Wait for `Linkage index built: 1190 canonical marks, 1030 known, 160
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
with `22 of 22 checks passed`. `python rehearse.py --keep` leaves that
cluster running so you can click through it.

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

## 4. The demo, rubric item by rubric item

Do rubric 1 before applying any fix. Cleansing corrects read 65, after which
`DL06EC1968` no longer appears in the camera data.

### Rubric 1: approximate matching (Plate Match, then Algorithm)

1. **A noisy typed plate.** Type `DL06EC1968` (camera read 65 recorded this;
   the vehicle is `DL06FC1968`) and press **Find matching vehicles**.
   - Result: **REVIEW**. `DL06FC1968` ranks first at about 35%, but "none of
     these" is 63%: `DL06EC1968` is itself a valid plate, so the string alone
     cannot tell.
   - Each candidate shows its evidence: the OCR edit `F->E`, colour, model
     and body type.
2. **Context cleanses it.** Choose what the camera saw (`WHITE`, `Honda`,
   `Activa 6G`) and search again: **AUTO**, `DL06FC1968` at 98%.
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

1. The first scan shows **1007 anomalies**:
   - 1064 can be fixed automatically, 27 need a person;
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
   record, on the teammates' laptops. The re-scan shows 27 reviews.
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
   - vehicles it could only call INSUFFICIENT_EVIDENCE go from **59 to 2**;
   - camera marks it could not attribute go from **160 to 27**.

   Show the Dashboard and **Unattributed** tabs before and after.

### Rubric 3: vibe coding (Vibe Coding)

Each step shows:

- the prompt we gave the assistant;
- the generated code, committed unchanged as `generated(NN)` (a verbatim copy
  is in `vibe/generated/`);
- every change we made after testing, as a `reviewed(NN)` commit whose
  message says what testing showed;
- a live, highlighted diff from the generated code to the code that runs now.

From a terminal, the same record is in `git log --oneline` and in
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
| Insert a vehicle, then match its photo | Plate Match: upload a photo whose vehicle is not registered (ABSTAIN). **RTO dashboard**, **Add record** with that plate (e.g. `TN-87-C-5106`, HYUNDAI, I20 ASTA, STARRY NIGHT BLUE). Match again | **AUTO**, that vehicle at 100% |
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
| The Data Quality page spins for 20 s after start | The first scan resolves every camera read once. Later scans take under a second |
| The hotspot address does not load | Add the firewall rule above, then check `http://THEIR-IP:8001/health` in a browser |

The Part A troubleshooting table is in
[`docs/part-a/RUNBOOK.md`](docs/part-a/RUNBOOK.md); all of it still applies.

---

## 8. Rebuilding and retraining (not needed for the demo)

The data, the trained models and the evaluation reports are all included.

```powershell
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
  main.py                  API: /api/v1 (Part A), /api/v2 (Part B)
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
vibe/                      prompts, generated snapshots, CHANGES.md (rubric 3)
docs/part-a/               Part A's README, runbook and report
PARTB_REPORT.md            the written justification
```
