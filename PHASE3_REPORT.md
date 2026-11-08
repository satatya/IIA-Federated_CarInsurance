# Phase 3 (Part C): context across databases, and the documents

*CSE656 Information Integration and Application, Group 4. Phase 3 builds on
the Part A mediator and the Part B matcher and cleansing engine; both still
run unchanged (`python rehearse.py`: 32 of 32 checks, 10 of them Phase 3's).
Every number below comes from `python -m phase3.evaluate`, scored against
`gt_phase3.json`, the truth the generator kept: no node gets it, and no
question is answered from it. The full tables are in [`mediator/phase3/EVALUATION.md`](mediator/phase3/EVALUATION.md).*

## 1. What is marked, and where it is shown

| # | Rubric item | Marks | Where | Section |
|---|---|---|---|---|
| 1 | Each database has at least 4-5 tables; entity information is spread over them and joined by FK-PK | 2 | **Linked Schema** page | 3 |
| 2 | Context discovered from the query results and beyond, across databases on different machines, through the FK-PK relationships; the user's (sub)query is federated; each database discovers its own context; the accumulated context stays related to the query | 3 | **Context Search**, tab *How it was federated* | 4 |
| 3 | The query context searches the unstructured data most related to it, which is integrated | 3 | **Context Search**, tabs *Documents* and *Answer* | 5 |
| 4 | The prompts, the generated code and our changes | 2 | the Claude chat history; `git log` | 8 |

The professor's feedback on Part B is answered in section 4: *"Distributed
databases should be handling the query on their end and should pass the query
results to the mediator instead of mediator handling all the query data
because there could be millions of records."* No node ever ships a table; the
million-challan test in section 4.6 shows what that buys.

## 2. The data

**Machines.** RTO, insurance and police run on the teammates' laptops, as in
Parts A and B. Camera, MoT and a news/social corpus run as separate node
processes on the mediator laptop, reached over HTTP exactly like the others.

**The Part A registers are untouched.** Same tables, same columns, same rows,
same build id (`bc258a9566d8`), so Parts A and B answer exactly as before.
Part A's GAV mapping is pinned to each agency's register (`schema_matcher.py`),
so a new table cannot change a Part A answer.

**The new tables are derived from the built data**, so they agree with what
Parts A and B show (`phase3/expand.py`, seed 20251017, reference date
2026-10-13):

- the owner on an ownership row is the holder on the register;
- the FIR of a theft is the `case_ref` the police register already carried;
- a claim is only made on a policy that really covered the loss date;
- a "no insurance" challan is issued only on a day the vehicle had no cover,
  and a "no PUC" challan only on a day it had no valid certificate;
- a camera challan cites the read whose measured speed broke the gantry's
  limit, and the plate as the camera read it, misreads included.

**Disagreements are injected and recorded.** In the expanded data:

- 68 camera reads see a vehicle after its theft was reported;
- 23 challans were issued after a theft;
- 13 offending vehicles had no insurance on the day of their accident;
- the RTO was never told about 10 scrappings and 9 thefts;
- 3 camera challans went to a misread plate;
- 1 recovery is dated before its FIR.

**People.** 1,411 people, each written down differently by each agency:

- the RTO copies the name exactly and writes a formal address;
- the insurer's call centre abbreviates the address ("#533 G Block, Patel
  Nagr, ND") and writes the phone with +91, a leading 0 or a hyphen;
- the police spell the name as the complainant says it, record an age instead
  of a date of birth, and describe the house by a landmark.

820 of them appear in more than one agency.

**The 12 vehicles of our sample photos are real plates.** They get a
registration detail (office, status) and nothing else. No invented owner,
FIR, claim or challan is attached to a real registration number.

**Documents** (`phase3/corpus.py`). 2,074 documents are written from the
rows, in the voice of whoever would have written them:

| Node | Documents | Kinds |
|---|---|---|
| Police | 401 | FIR narratives 115, scanned FIR copies 30, e-challan notices 220, untraced reports 22, recovery memos 14 |
| Insurance | 330 | claim intimations 107, surveyor reports 90, settlement and repudiation letters 86, scanned claim forms 18, surveyor photos of plates 26, investigation notes 3 |
| RTO | 618 | transfer applications (Form 29/30) 462, loan-closure NOCs 140, scanned registration certificates 16 |
| Camera | 281 | evidence frames 217 (the Part B images), hotlist alerts 64 |
| MoT | 296 | failed-test slips 280, scanned PUC certificates 16 |
| Web | 148 | theft reports 24, accident reports 24, hit-and-run appeals 6, social posts 66, unrelated news 28 |

Scans are rendered as page images with print noise (rotation, blur, specks,
a stamp, a fold) and saved as image-only PDFs. Photos use Part B's plate
renderer. Both are read back with the same OCR engine Part B uses. So the text
a search sees for a scan is OCR output, misreads included: "0ccurrence",
"Compiainant", "Dwarka Sector 1o", and a workshop photo of RJ 2D 7025 read as
"RI2D7025". Nobody typed it in.

## 3. Rubric 1: several tables per database, joined by FK-PK

| Database | Tables (rows) | FK-PK edges |
|---|---|---|
| RTO | `vehicle_register` (972), `registration_detail` (972), `ownership` (1,422), `owner` (1,297), `hypothecation` (409), `financer` (7), `rto_office` (387) | 6 declared |
| Insurance | `motor_policy` (1,063), `policy_holding` (1,063), `policyholder` (820), `premium_receipt` (1,063), `claim` (107), `surveyor` (16), `agent` (21) | 6 declared |
| Police | `theft_and_scrap_register` (179), `fir` (115), `fir_vehicle` (150), `fir_party` (240), `person` (209), `police_station` (56), `challan` (603), `traffic_offence` (14) | 5 declared + 1 discovered |
| Camera | `anpr_read` (2,043), `read_capture` (2,043), `read_alert` (217), `camera_unit` (22), `gantry` (11) | 4 declared + 1 discovered |
| MoT | `compliance_report` (20), `inspection` (2,934), `inspection_defect` (415), `certificate` (2,654), `test_centre` (43) | 3 declared |

```
rto        vehicle_register <- registration_detail -> rto_office
                            <- ownership -> owner
                            <- hypothecation -> financer
insurance  motor_policy <- policy_holding -> policyholder, agent
                        <- premium_receipt ;  motor_policy <- claim -> surveyor
police     theft_and_scrap_register.case_ref ~> fir -> police_station      (~> discovered)
           fir <- fir_vehicle ;  fir <- fir_party -> person ;  challan -> traffic_offence
camera     anpr_read <- read_capture -> camera_unit -> gantry ;  anpr_read <- read_alert
           anpr_read.gantry_location ~> gantry.gantry_name                 (~> discovered)
mot        inspection -> test_centre ;  inspection <- inspection_defect, certificate
```

How the edges are known:

- **Declared.** The new tables carry `REFERENCES` clauses. Each node reads
  them itself with `PRAGMA foreign_key_list`; nobody configures them.
- **Discovered.** The Part A registers cannot be rebuilt to declare a foreign
  key. Instead each node profiles its own data for **inclusion dependencies**:
  if almost every value of a text column occurs in another table's key, the
  column references that key.
  - The check samples 60 distinct values first, then confirms on all of them.
  - It finds exactly the two links nobody declared:
    `theft_and_scrap_register.case_ref -> fir.fir_no` (100% contained) and
    `anpr_read.gantry_location -> gantry.gantry_name`.
  - It finds no spurious ones.
- **Indexed for scale.** Every foreign-key column is indexed. Every plate
  column has an **expression index** on the plate with spaces and hyphens
  removed, built from SQLite's own functions so that DB Browser and the
  teammates' tools can still write to the table. A plate lookup is a B-tree
  search however large the table (section 4.6).

Each node also knows which of its columns hold keys that mean something in
another database: plates, chassis, FIR, challan, claim and policy numbers,
read ids, names, phones. That **key catalogue** is the mediator's knowledge
(GAV: the mediator owns the mapping), sent with every sub-query.

## 4. Rubric 2: context discovery with query pushdown

### 4.1 The protocol

The mediator sends each node a sub-query: anchors, a time window, the
question's words, a budget, and the key catalogue. For example:

> plate DL64SWV3327 · FIR FIR/2026/2343 · a person named "Yashvi Pandya" ·
> challan\_status = 'Pending' on `challan`

The node runs it on its own database and returns:

- the related rows, each with a relevance score, the hop at which it was
  reached, and the edge it was reached through;
- the keys found in those rows that mean something elsewhere;
- its statistics: rows examined, rows returned, the SQL it ran;
- summaries of what it chose **not** to ship ("1,212 challans share this
  offence code; not shipped").

### 4.2 At the node: `node_template/context_engine.py`

1. **Anchors as indexed SQL.**
   - A plate is compared through its expression index.
   - A phone is compared on its last ten digits.
   - A name is blocked by token prefix in SQL, then scored with a part-wise
     Jaro-Winkler (first name to first name, surname to surname, initials
     allowed). Whole-string Jaro-Winkler rated "Siddharth Prasad" and
     "Siddharth Sharma" above 0.9 because of the shared prefix, which pulled
     strangers into the context until we changed it (`reviewed(18)`).
   - An insurer's free-text FIR reference is matched on case number and year.
   - A filter on a table is validated against the schema and bound, never
     spliced.
2. **The walk.** The walk is best-first from the anchors, along the
   discovered graph, two hops by default. A row's score is its parent's score
   × a decay per hop (0.7) × an edge weight × a fan-out penalty
   1/(1 + ½log₂ n). A row that mentions a question word scores 1.25×; a row
   dated outside the question's window scores 0.5×.
3. **Roles, read off the schema.** A *link* table (two or more foreign keys
   out: `ownership`, `fir_party`, `policy_holding`) is passed through without
   counting a hop. A *lookup* table (referenced, refers to nothing, holds no
   key and no date: `rto_office`, `traffic_offence`, `gantry`) is reported
   but never walked through.
4. **Bounds.** A parent with more children than the fan-out cap (25) is not
   expanded; its count is reported instead. Rows under the threshold (0.15)
   are dropped. The response is capped at the request's limit.

### 4.3 At the mediator: rounds (`phase3/federation.py`)

- **Round 1** sends the user's keys to every node that holds that kind of
  key, in parallel.
- **Between rounds**, the mediator merges the returned keys and weights each
  by its row's score × a key-type weight (a chassis or FIR number carries
  more than a name) × a round decay (0.85). Insurers' FIR references are read
  into FIR numbers by the RDR rules (section 6). Keys under 0.28 stop there.
  A key is never sent back to the node it came from, nor twice to the same
  node.
- **Rounds 2 and 3** carry the surviving keys to the nodes that have not seen
  them. Typical keys: the FIR number on a claim (insurance to police), the
  other vehicle in an accident (police to everyone), the owner's phone (RTO
  to insurer and police).
- **Part B's matcher joins in.** For a plate in the question, the reads and
  records Part B ties to it under another spelling become anchors too: camera
  reads by id, a police record written with a typo.
- **Context through time and place.** A hit-and-run FIR names no offending
  vehicle, only a witness's partial number. The mediator asks the camera node
  for the reads at that gantry in the 90 minutes after the accident, matches
  the partial number against them, and carries a fitting plate on at full
  weight. In the demo data this finds the true offender, its owner and its
  insurer, and verifies the news appeal that printed the partial number.

### 4.4 Questions with no key: selection and semi-join

"Stolen Grand i10 Nios cars seen on cameras after the theft" names no record. Each condition
goes to the node that can evaluate it, and the plan runs in four steps:

1. The nodes estimate how many rows match (`estimate_only`: nothing shipped).
   Here the police have 45 stolen vehicles; the RTO has 31 Grand i10 Nios.
2. The most selective condition runs first and ships only its plates (31).
3. The next node gets those plates as a restriction (a semi-join), and its 5
   matching plates come back.
4. The cross-source condition "after the theft" (police FIR dates against
   camera reads) is checked on the joined context. 4 of the 5 meet it.

### 4.5 From rows to an answer

`entity.py` resolves people and vehicles across agencies (section 7).
`integrate.py` then builds three things from the resolved context:

- **One timeline**: registrations, ownership changes, loans, policies,
  claims, FIRs, recoveries, scrappings, challans, sightings, alerts and
  inspections, each tagged with its source.
- **The findings no single agency could make.** Examples: seen or challaned
  after a theft; a theft claim settled for a vehicle still on the road; an
  RTO record never told about a scrapping; uninsured on the day of an
  accident; a claim citing an FIR that names another vehicle; a "no PUC"
  challan contradicted by a valid certificate; a camera challan that Part B's
  matcher puts on a different vehicle; a hit-and-run's possible offender.
- **A relationship graph**: OWNS, INSURES, CLAIMED, CITES, the role in an FIR,
  CHALLANED, SEEN\_AT.

### 4.6 Results

**Context for 60 seed vehicles** (15 stolen, 15 in accidents, 15 challaned,
15 ordinary). "Relevant" means rows truly about the vehicle and its own
events (tier 1), plus, one step beyond, the other vehicle in its FIRs and its
owners' other vehicles (tier 2). Lookup tables are left out of both counts.

| Variant | Precision | Recall, tier 1 | Recall, beyond | Rows shipped | Rows held | Sub-queries |
|---|---|---|---|---|---|---|
| Pushdown with relevance control (ours) | **97.2%** | **97.7%** | 50.8% | 59 | 21,587 | 10 |
| One round only | 98.2% | 97.7% | 12.4% | 37 | 21,587 | 5 |
| No relevance control (decay 1, no threshold, no fan-out cap) | 8.8% | 98.1% | 98.2% | 798 | 21,587 | 11 |

- Relevance control keeps the context about the question: 97% precision,
  against 9% when every reachable row is followed.
- The second and third rounds are what reach beyond the first answer:
  tier-2 recall goes from 12% to 51%.
- A naive mediator ships all 21,587 rows for every question. Pushdown ships
  59 on average.

**Questions with no key.**

| Question | Truth | Found | Rows shipped (semi-join) | Rows if every condition shipped its matches |
|---|---|---|---|---|
| Stolen Grand i10 Nios cars | 5 | 5 | 36 | 76 |
| Pending challans of stolen vehicles | 6 | 6 | 51 | 323 |
| Scrapped vehicles | 30 | 30 | 30 | 30 |

**A million records.** We loaded a copy of the police database with
1,000,603 challans and ran the same `/context` sub-query for a stolen plate.
It took **1.4 ms**, examined 44 rows, and returned 8. The plan was `SEARCH
challan USING INDEX p3_ix_ch_plate (<expr>=?)`. Reading the table instead
took 2.0 s and would ship 110.7 MB. What leaves a node is bounded by the
request, not by the size of the database.

## 5. Rubric 3: the unstructured data, searched with the context

### 5.1 At the node: `node_template/doc_index.py`

Each node indexes its own documents into `docs/index.db`, using only the
standard library: nothing new to install on a teammate's laptop. The index
holds:

- **Postings** for BM25.
- **Keys** found in the text at indexing time: plates, FIR numbers in their
  common written forms, challan, claim and policy numbers, phones, read ids.
- **A 3-gram index over the plates it found.** An OCR'd plate may be off by a
  character, so a plate in a query also matches indexed plates within one
  edit (two for long plates). Candidates pass a 3-gram count filter (a string
  within k edits shares at least |G| − 3k of its grams) and then an
  edit-distance check: Week 9's approximate similarity join.
- **Prefix filtering for the words.** Query terms are sorted by document
  frequency, rarest first, and only the postings of that prefix are read.
  Terms in more than 35% of the documents are never read: a document sharing
  none of the rare terms cannot reach a useful score.

### 5.2 At the mediator: `phase3/documents.py`

1. **The context becomes a document query.** The keys come from the
   entities that matter most: plates, FIR, challan, claim and policy numbers,
   phones, read ids. The words are the resolved people's names, the model and
   colour, the places and what happened.
2. **Every node searches its own documents** and returns its top 8 as
   snippets. No document body travels yet.
3. **The mediator fetches only those candidates and verifies each one**
   against the context:
   - a plate it names, exactly, within one OCR edit, or as the partial plate
     a reporter printed ("DL 35 AX \*\*39");
   - a key it cites (FIR, claim, challan, read);
   - a resolved person it names;
   - the model it describes, against the registered model;
   - its date, against the vehicle's events.

   A document with **no key at all** is attached when it describes the same
   model, at a place where that vehicle had an event, within a week of it.
   That is how an accident report that never printed the plate is tied to the
   FIR: "no plate, but a Harrier at Habitat Centre, 2 day(s) from: Rash
   driving causing hurt (FIR/2026/6853)". A document that cites a plate or a
   record number the context does not hold is about another vehicle, and is
   never attached this way.
4. **Verified documents are integrated.** They are attached to the vehicles
   and events they are about, and the facts they state are compared with the
   databases. A challan notice's printed status is now "Paid". An owner says
   a challan is paid while the police record says pending. A post disputes a
   camera challan. A photographed plate reads one character off. Each fact is
   marked as agreeing, contradicting, or new. Documents a node ranked but the
   context does not support are kept apart.

### 5.3 Results (55 of the 60 seed vehicles have relevant documents)

| Ranking | P@5 | MRR | nDCG@10 | Recall@20 |
|---|---|---|---|---|
| Words only (BM25) | 36.7% | 0.945 | 0.620 | 55.9% |
| Keys only (exact and approximate) | 68.0% | 1.000 | 0.956 | 91.9% |
| The nodes' ranking (keys + words) | 56.0% | 1.000 | 0.821 | 84.5% |
| **Verified at the mediator (ours)** | **70.9%** | **1.000** | **0.997** | **100%** |

- 98.3% of the documents integrated after verification are truly relevant.
- 4 were attached with no plate or number in them at all.
- Words alone retrieve documents about other vehicles of the same model in
  the same city.
- Keys alone miss documents that name no key.
- Verification against the context fixes both.

## 6. Ripple Down Rules (Week 8)

`phase3/rdr.py` follows the lecture's pipeline: tokenise, look phrases up in
a lexicon (longest match first), assign candidate tags, write pattern
symbols, label with RDR, and standardise the values.

**How the trees work.** Each tree is a binary tree of rules. A rule has a
condition, a conclusion, an EXCEPT child (tried when it fires) and an ELSE
child (tried when it does not). The last rule that fired gives the
conclusion; the path taken is the trace.

**Rules can be added while the system runs.** Conditions are data
(`[feature, operator, value]`), so rules are listed, traced, saved to JSON
and added from the **Rules (RDR)** page. A new rule goes where the walk
ended, and the case that prompted it is stored with it as the cornerstone
case. Example: "is it fine if my challan was paid?" tags "fine" as a traffic
fine. Clicking the word fills in an exception; once added, that case is read
correctly and "pending fines of stolen cars" still asks about challans. The
rehearsal checks exactly this.

There are four trees:

| Tree | Reads | Result |
|---|---|---|
| ADDRESS (29 rules) | composite addresses from the three agencies | house, block, building, landmark, street, area, city, state, PIN, with patterns such as `^KACSP` |
| VEHICLE (7 rules) | "Grey Maruti Suzuki Brezza ZXI", "Brezza (maruti)", "white honda city" | colour, make, model, trim |
| FIR\_REF (7 rules) | "FIR No. 4481/2025, PS Sarai Kale Khan", "4481/25", "fir no 1271 dt 2026" | FIR/yyyy/nnnn |
| QUESTION (32 rules) | the user's question | plate, FIR, name, model, colour, place, intent, status and time tags; `nlq.py` builds the structured query from them |

**Exceptions do the real work.** For example:

- "city" is not the Honda City unless a make or colour is nearby;
- "may" is not May before a verb;
- a hotlist "hit" is a camera sighting, not an accident;
- a city right after a city is the state ("New Delhi, Delhi").

**Results.**

- **Questions:** 39 of 39 labelled questions are read correctly in every
  slot: keys, intents, status, filters and time window.
- **Addresses:** area and city 100% for all three agencies; PIN, read or
  inferred from the locality, 100% / 99.6% / 98.1% (RTO / insurer / police);
  house number 100%.
- **FIR references:** 17 of 17 insurers' references read correctly (rules F1
  to F4).

## 7. Entity matching and relationship discovery (Week 9)

`phase3/entity.py` works in four steps:

1. **Blocking.** Only records sharing a phone, a surname block, a first-name
   block or a vehicle are compared. That keeps 13,212 of 1,505,993
   cross-agency pairs (a 99.1% reduction) and every true pair.
2. **Priority-ordered rules.** The first rule that applies decides, and the
   decision carries its rule id:

   | Rule | Condition | Decision |
   |---|---|---|
   | P1 | same mobile number and names agree | match |
   | P2 | ages contradict by more than 2 years | non-match |
   | P3 | tied to the same vehicle and names agree | match |
   | P4 | names disagree and nothing is shared | non-match |
   | FS | otherwise, Fellegi-Sunter | match, non-match, or review |

   The Fellegi-Sunter m and u probabilities are fitted on half of the people
   and tested on the other half.
3. **Clustering.** Matches merge transitively into golden records. The
   survivorship rules take the RTO's name and date of birth, the commonest
   phone, and the RTO's address.
4. **Relationships.** OWNS, INSURES, CLAIMED, CITES, the role in an FIR
   (complainant, accused, injured, witness), CHALLANED, SEEN\_AT.

Results on the held-out half:

| Method | Precision | Recall | F1 |
|---|---|---|---|
| Name similarity alone (≥ 0.9) | 94.6% | 99.4% | 97.0% |
| Rules P1-P4 only | 100% | 99.8% | 99.9% |
| **Rules, then Fellegi-Sunter (ours)** | **100%** | **100%** | **100%** |

Name similarity alone makes 29 false matches: people with similar names.
Rule P2 settles most non-matches (5,454 decisions); Fellegi-Sunter settles
the 229 pairs the rules leave. These scores are high because the generated
variants are milder than real clerical noise (section 9).

## 8. Rubric 4: the prompts, the generated code and our changes

**The prompts and uploads** are the Claude chat history of this project. For
Phase 3:

- the rubric and the professor's feedback, pasted in;
- the Week 8 (Ripple Down Rules) and Week 9 (entity matching) slides,
  uploaded;
- our answers to the design questions: which documents to include (FIR
  narratives, claim and surveyor notes, scans and photos, news and social
  posts, and challans, pending and paid); a question box plus a form; camera
  and MoT as nodes on the mediator laptop; the Vibe Coding tab kept hidden.

**The generated code and our changes** are in `git log`, with Part B's
labels:

| Commit | What it holds |
|---|---|
| `team:` (8ce96cd) | our own changes: the Vibe Coding tab hidden, our sample-photo vehicles registered |
| `generated(17)` | Phase 3 data: the new tables, the expansion, the documents |
| `generated(18)` | pushdown at the nodes: `/context`, `/search`, the document index |
| `generated(19)` | the mediator's half: RDR, questions, rounds, entity matching, documents |
| `reviewed(18)`, `reviewed(19)`, `reviewed(21)` | what testing and review showed, and what was changed; each message says why |
| `generated(20)` | the pages, the build command, the rehearsal checks |
| `generated(21)` | the evaluation, this report and the README |

To see them:

```
git log --oneline 339edb9..HEAD      # every commit since Part B
git show af81ec2                     # one change after testing, with its reason
git diff c73427a b926b49 -- mediator/phase3/rdr.py   # generated vs reviewed, one file
```

The same record is kept in `vibe/`, so it survives without the `.git`
folder:

- `vibe/prompts/00-request-phase3.md` summarises the request;
- `vibe/prompts/17-*.md` to `21-*.md` give the scope of each step (there was
  no separate prompt per step);
- `vibe/generated/17-*` to `21-*` hold the files exactly as generated;
- `vibe/CHANGES.md` lists every reviewed change with its reason.

The `reviewed` commits record testing that changed the code. Examples:

- whole-string Jaro-Winkler pulled strangers into the context;
- "UNKNOWN" was taken for a plate and joined every hit-and-run to every
  other;
- the selection phase shipped more than its semi-join saved;
- the tokenizer split "i10" and "B-604";
- a time window was applied to the whole question instead of the intent it
  followed.

## 9. Limitations

- **The data is synthetic.** Names, addresses and phones vary across agencies
  in the ways we generated, which are milder than real clerical noise. That
  is why person matching scores 100%; the comparison with name similarity
  alone (29 false matches) is the informative part.
- **The rehearsal runs on one laptop.** The three agency nodes are separate
  processes, each with its own database, reached over HTTP. In the
  evaluation room they are the teammates' laptops behind tunnels or a
  hotspot, and a tunnel adds its own delay to every round trip. A question
  takes up to three rounds of parallel calls, plus one document search, so
  the times in section 4.6 are lower bounds for the evaluation room.
- **Phone lookups scan.** Agencies format phones differently, so a phone
  anchor compares the last ten digits with LIKE. A production node would
  store a normalised phone column and index it, as it does for plates.
- **Names can collide.** Inspectors, agents and investigating officers draw
  from the same name pool as the owners. A document naming an inspector who
  shares an owner's name is ranked by its node, but stays unverified because
  nothing else in it fits the context.
- **The expansion is meant to run once**, on the mediator laptop, and be
  shipped (`python -m phase3.build`), as the Part A build was. The teammates
  must run what was shipped, not a rebuild of their own.
