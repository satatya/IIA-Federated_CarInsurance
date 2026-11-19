# What we changed in the generated code

Every step below was generated from the prompt in `vibe/prompts/`, committed unchanged as `generated(NN)` (a verbatim copy is in `vibe/generated/`), then tested. Each fix the team made afterwards is a separate `reviewed(NN)` commit whose message says what testing showed and why the code changed. `git log --oneline` shows the sequence; `git diff <generated> <reviewed>` shows any change.

## Part B plan: data integration under uncertainty


## 01 — Plate text: normalisation, grammar and repair

- **generated** `812f136`: plate text normalisation, grammar and repair (3 files)
- **reviewed** `d5f0910`: fix format_as and IND-badge stripping found by doctests (+15/-10 lines)
  > - format_as had a dead 'if False' branch and doctests that expected DL-3C-AB-1234; our grammar segments DL3CAB1234 as district 3, series CAB, so the correct output is DL-3-CAB-1234. Simplified to one join.
  > - normalise('INDORE') returned 'ORE': OR is a real (old Odisha) state code, so the badge rule fired on a word. Now the badge is stripped only when the remainder is 8-11 characters long and starts with a state code.
- **reviewed** `ecb9e37`: series letters without I or O, the Bharat series, and C read for 0 (+50/-13 lines)
  > Tested on 13 real plate photos the team collected. Only 6 came out right as the first hypothesis:
  > - KA 19 EQ 0001 and HR 26 DQ 5551 read as KA19EO0001 and HR26DO5551. RTOs do not issue I or O in a series, precisely so that nobody confuses them with 1 and 0. A series that reads with an O is therefore a misread. is_valid() now rejects one, and repair() offers O->Q or O->D (and I->J/L/T) inside the series only, since state codes such as OD keep their O. A '0' read in a series slot no longer becomes O, and Q now ranks before D.
  > - 23 BH 4962 B (Bharat series, issued since 2021) matched no grammar. The shutterstock watermark under it won the region contest. parse() and is_valid() now accept YY BH NNNN X(X), and format_as() lays it out.
  > - KA 02 MP 9657 in a font whose 0 the OCR reads as C or G gave KA62MP9657 only. C->0 is now a (dearer) repair, so KA02MP9657 is offered too.
  > The registered plates the generator makes never contain I or O in a series, so the register is unaffected.

## 02 — Plate images and OCR

- **generated** `e1874d8`: plate image rendering and RapidOCR wrapper (7 files)
- **reviewed** `5651828`: replace PIL Kernel motion blur that crashed on 'bad' quality (+6/-3 lines)
  > PIL's ImageFilter.Kernel only supports 3x3 and 5x5 kernels; the generated code asked for 7 or 9 and raised 'bad kernel size' on every bad-quality render. Motion blur is now the mean of k horizontally shifted copies in numpy. Measured after the fix: bad captures read 37% exact single-pass, 67% with four passes plus grammar repair.
- **reviewed** `8f968d3`: fix two-row plate assembly and fragment ranking in read_image (+63/-29 lines)
  > Testing on square (two-row) plates and car photos showed two defects in the generated read_image:
  > - the two-row reading was stitched from detector fragments with a sort key that always referenced the image's first line, so rows came out in the wrong order (MH12XY4321 read as MH12XY1432); each row is now recognised on its own crop and joined top to bottom, and the enhancement passes run row by row;
  > - fragments such as 'AB123' accumulated weight across passes and outranked the full plate; readings outside the 8-11 character length of an Indian mark are now down-weighted. Result: two-row plates 3/3 correct (were 0/3), car photos 12/12.
- **reviewed** `c090e99`: turn off the OCR angle classifier; widen read_image regions (+46/-12 lines)
  > Two problems found by re-reading 400 labelled captures:
  > - RapidOCR's text-direction classifier rotated about 2% of upright plate crops by 180 degrees and read garbage. For example, DL 05 HXW 7930 came back as "0E6L MXH S010" in all four passes. That was the only capture in 2653 whose true vehicle the candidate filter lost. With the classifier off, single-pass exact reads rose from 351 to 360 of 401.
  > - A 180-degree reading is now tried only when no upright pass fits the plate grammar, and it is kept only if it does.
  > - read_image cut off blurred outer characters ("DL3FA77" for DL3FA7717). It now also tries the whole image as a crop, plus each detected line widened by 0.6 of its height.
  > - On 120 rendered plates, top reading exact rose from 84% to 95% (poor) and from 65% to 77% (bad). Good and fair stay at 100%.
  > - An upside-down photo is retried turned round.
- **reviewed** `a312cc6`: read each row of a square plate from the box that fits the grammar (+32/-12 lines)
  > On the team's photos of two-row plates, the detector's box for the top row "KA 19" ended before the 9. The pattern printed inside the large characters confuses it, so the plate read KA1 EO1316.
  > Each row is now read from the detector's box and from a widened one. The pair whose joined reading best fits the plate grammar is kept, and the enhancement passes use those boxes. A widened box that swallows an edge or the IND badge loses on grammar.
  > Over the 13 photos (single-line, two-row, yellow commercial, green EV, Bharat series, one decorative sticker), the OCR's first hypothesis is now right for 8, up from 6. With each photo's vehicle put in the register, the matcher ranks the true vehicle first for 11 of the 12 distinct photos (one photo is a copy of another). The twelfth is the decorative sticker, in which the detector finds no text.

## 03 — Data generator v2: context, images, real OCR, injected anomalies

- **generated** `8342782`: data generator v2 with catalog, camera images, real OCR and injected anomalies (7 files)
- **reviewed** `5658678`: tune capture quality mix and keep mistyped insurer plates spaced (+25/-2 lines)
  > - The first small build produced 5.7% misreads; measurement showed only poor (13%) and bad (38%) captures misread, so the mix moves a little towards them (good 40, fair 25, poor 22, bad 13) for about 8% noisy reads.
  > - A mistyped insurance plate that broke the grammar was stored compact (DL3CA1234), so the record carried a second, accidental format anomaly. _spaced_like() now lays it out in the insurer's spaced style, as a clerk would type it.
- **reviewed** `55b4a3f`: label matcher captures by register membership; over-sample near twins (+14/-5 lines)
  > Found by the training harness:
  > - generate_match_dataset drew "registered" captures from the whole fleet, including the 40 vehicles the RTO never registered. About 4% of the captures labelled registered had no register entry to find. The fleet now carries a registered flag, and the label uses it.
  > - Near-twin vehicles made up only about 6% of captures, too few to measure the case where plate evidence runs out. They are now drawn at 15%.
  > - Every twin pair also differed in colour. Now 35% share it, so only the make and model separate them.
  > - Camera reads start with cleanse_status "as_recorded" rather than NULL, so the schema matcher has values to recognise.
- **reviewed** `20839ba`: near-miss unregistered vehicles in the matcher's captures; --match-only (+46/-4 lines)
  > The cleansing evaluation found two clear, four-pass reads of an unregistered DL9P0859 automatically attributed to the registered DL96P0819, two unlikely edits away. The labelled captures never showed the matcher such a case: unregistered vehicles were freshly minted plates, usually three or more edits from anything registered.
  > - 15% of captures are now of unregistered vehicles. 60% of those carry a near miss: a valid plate one or two keystrokes from a registered one.
  > - `cluster_build.py --match-only` re-renders just the matcher's captures from ground_truth.json. Same fleet and seed, so they come out exactly as a full build would make them, and no agency bundle changes.
- **reviewed** `853f746`: fleet neighbours and non-plates in the matcher's captures (+91/-21 lines)
  > Error analysis of the matcher's wrong automatic attributions:
  > - Unregistered DL22ZET5322, read the same way by all four OCR passes, was attributed to registered DL2ZET5322 at 0.98. That needs an inserted '2' that the OCR almost never produces, but the camera saw a white lookalike-model hatchback, and the context outweighed the plate.
  > - The near-miss unregistered vehicles in the captures had random models and colours. So the scorer never saw an unregistered vehicle that looks like its registered neighbour, and never learned that agreeing context does not beat a plate that explains itself.
  > Real fleets produce exactly that: a company's or a taxi operator's vehicles carry consecutive numbers in one series, on one model, mostly in one colour. 35% of the near misses are now fleet neighbours. They share the series, the number differs by 1-9, the model is the same, and the colour matches 70% of the time.
  > Plates typed as garbage (XX99ZZ9999, POLICE) went to review with P(none) about 0.1, because nothing in training was not a plate. 3% of captures now read something that is not a plate: a sign (TAXI, POLICE, ON TEST), a cut-off plate, or a plate no state issues.
  > Five-fold cross-validation (reviewed(11)) needs more test reads per kind, so the default is now 4000 captures.

## 04 — Cluster build v2 and node data versions

- **generated** `0099814`: cluster build v2 and node data_version for change detection (6 files)
- **reviewed** `c208927`: edit records on a node's own dashboard; re-package bundles without a rebuild (+214/-78 lines)
  > The instructor will modify records, some of them on a teammate's laptop. The node dashboard could add and remove a record but not change one. A change meant typing an UPDATE into the SQL console, with the token, under time pressure.
  > - Each row now has Edit. It fills the add form with the row, and saving updates that row by its original key. The mediator sees the change on its next query, through data_version.
  > - Datetime fields keep their seconds (step=1). Without that, the browser refused to submit a form holding an existing timestamp. Playwright caught it: the save silently did nothing.
  > Shipping the new dashboard must not mean regenerating the data, so:
  > - `cluster_build.py --bundles-only` re-zips dist/ from the databases already built. It refuses if a shipped table's identifiers no longer match the manifest. The build id stays bc258a9566d8, and the databases in the new zips are byte-identical to the old ones.
  > - Bundles no longer pick up __pycache__, venv, logs or test databases from node_template/.
  > node/ (the standalone copy of the node code) is synced with node_template/.
- also changed by **reviewed(03)** `20839ba`: cluster_build.py
- also changed by **reviewed(03)** `853f746`: cluster_build.py
- also changed by **reviewed(18)** `af81ec2`: node_api.py

## 05 — Schema matching for the new attributes, with instance evidence everywhere

- **generated** `20374af`: schema matching for Part B attributes with instance evidence everywhere (7 files)
- **reviewed** `5f66d41`: map the camera's OCR passes and cleansing status into the global schema (+31/-3 lines)
  > The cleansing engine needs two camera columns the generated global schema did not describe: the stored OCR passes (the image evidence) and the cleansing status. Without global attributes for them, the engine would have to name local columns, which Part A's wrappers never do. Two attributes are added:
  > - ocr_evidence: every OCR pass, as JSON. The recogniser checks for a passes list.
  > - quality_status: the cleansing status. The recogniser checks the engine's status vocabulary.
  > Results on the rebuilt data:
  > | Regime | Correct | |---|---| | As shipped | 48/48 | | Abbreviated | 47/48 | | Synonymous | 34/48 | | Opaque | 21/48, with 26 left unmapped (safe) |
- also changed by **reviewed(12)** `52e9cd9`: schema_matcher.py

## 06 — Similarity measures from the Week 6–8 lecture

- **generated** `618cfae`: lecture similarity measures library (3 files)
- **reviewed** `69d74e5`: drop the rapidfuzz fast path for Jaro and Jaro-Winkler (+6/-2 lines)
  > An equivalence test of the pure-Python measures against the rapidfuzz fast path (5,000 random plate-like pairs) found Jaro disagreeing: rapidfuzz and jellyfish floor the transposition term (t // 2), while the lecture's formula uses t / 2. They differ whenever an odd number of common characters are out of order, e.g. 7P77DX0K vs L007P4ZLW64 scores 0.438 there and 0.383 by the lecture. The prompt asked for the fast path only where results are identical, so Jaro and Jaro-Winkler now always run the lecture's version. Levenshtein and OSA keep the fast path: 0 mismatches in 10,000 comparisons.

## 07 — Learned noisy channel (weighted edit distance)

- **generated** `90df2e2`: learned noisy-channel edit distance (OCR and typing) (3 files)
- **reviewed** `b6a296e`: add a mixture channel for plates typed into the search box (+30/-0 lines)
  > A plate typed by a person may carry OCR-style errors (copied from a camera frame) or keyboard errors. Scoring it under the OCR channel alone treats a transposition as two substitutions. Scoring it under the typing channel alone treats O/0 as a keystroke slip.
  > MixtureChannel scores under both: -log(0.5 P_ocr + 0.5 P_typing). The explanation comes from whichever channel explains the reading better, and is tagged with that channel's name.

## 08 — Candidate generation (filter) and PPJoin

- **generated** `00784ec`: plate candidate index (exact, lookalike, q-gram count filter, TF-IDF) and PPJoin (3 files)
- no changes were needed after testing

## 09 — Context models: colour, make/model, names, journeys

- **generated** `7f974df`: context models for colour, make/model, owner names and journeys (3 files)
- **reviewed** `9974a67`: learn what the camera's make/model/type call is worth (+79/-0 lines)
  > The generated features scored model agreement as a fixed 1 / 0.5 / 0.15 / 0 and type agreement as 1 / 0. In the near-miss cases above, a coincidental "sibling model" or a common bus colour carried a wrong attribution. On that scale, "different make" (camera wrong only 3% of the time) weighed barely more than "same make, other model".
  > VehicleModel learns log-likelihood ratios instead:
  > log P(category | same vehicle) - log P(category | another vehicle)
  > It is fitted on the training captures. Result: same model +3.47, sibling +1.27, same make -1.07, different vehicle -3.35, no evidence 0. These are the same kind of evidence as the colour model, so the scorer can weigh them.

## 10 — Scorer and resolver: combine evidence, decide under uncertainty

- **generated** `a9c5357`: conditional-logit scorer with calibrated bands, read and record resolvers (5 files)
- **reviewed** `9cc6198`: decide on P(top) and P(none) instead of P(top) alone (+90/-53 lines)
  > While writing the training harness it became clear that a single threshold on the top probability cannot tell two situations apart:
  > - near-twin plates splitting the probability (0.5 / 0.45, P(none) small), which a person can settle in seconds from the image, and
  > - a read that no registered vehicle explains (P(none) large).
  > The generated bands abstained on both. Now:
  > - AUTO if P(top) >= tau_auto
  > - ABSTAIN if P(none) >= tau_none
  > - REVIEW otherwise
  > Costs stay as before: wrong auto 20, review 1, missed 3. For perfectly calibrated probabilities the Bayes thresholds follow directly from them: tau_auto = 0.95 and tau_none = 0.67. tune_bands searches both thresholds on held-out reads, vectorised, and breaks ties towards the Bayes values. "best" is reported only for an AUTO decision; the shortlist is always returned.
- **reviewed** `5b8c79a`: share the plate index correctly; widen the temperature search (+3/-3 lines)
  > Two fixes:
  > - `index or PlateIndex(...)` treated an empty shared index as false, because PlateIndex defines __len__. Every resolver then quietly built a private index. Vehicles added later through the shared one were invisible to it. The check is now `is not None`.
  > - On the full data the temperature landed on the edge of its search grid (0.5), so the true optimum lay outside it. The grid is now log-spaced from 0.05 to 4.
- **reviewed** `3284471`: return every scored candidate, not only the top ten (+3/-0 lines)
  > The cleansing engine caches each camera read's resolution and must know which register changes can alter it. A change to a plate that was scored but not shown can still move the probabilities, so resolve() now also returns candidate_plates (the full set).
- **reviewed** `5860e5b`: teach "none" how well a read explains itself; cost-floored bands (+69/-14 lines)
  > Found by evaluating cleansing against the ground truth:
  > - An unregistered DL9P0859, read identically by all four passes, went to DL96P0819 at P = 0.9999. P(none) depended only on best_plate_ll, so a confident valid read of an unregistered plate looked no different from a garbled one. New none features:
  > - self_gap: how much better "the plate is exactly what was read" explains the read than the best registered vehicle;
  > - best_ctx: whether that vehicle's colour, make and type agree;
  > - self_support: how many passes agree;
  > - two interactions with confidence and support.
  > - Record repair proposed DL23CPZ0850, five edits from DL9P0859, only because the model of motorcycle matched. That candidate came from the TF-IDF channel, which exists for garbled OCR. A data-entry slip is one or two keystrokes, so record candidates now need an exact, lookalike or q-gram (ED <= 3) channel. The record none option also gains self_gap.
  > - The scorer uses the learned VehicleModel ratios when available.
  > - Costs: a wrong automatic attribution now costs 50 reviews, not 20. That puts the Bayes auto threshold at 1 - 1/50 = 0.98, the auto band of lecture p81.
  > - The tuned bands overfit validation (0 wrong autos there, 2-3 on test), so the deployed bands are never more aggressive than the Bayes bands:
  > - tau_auto >= 0.98;
  > - tau_none >= 0.67. The captures hold 15% unregistered vehicles, far more than the roads, and the tuned 0.30 abstained on real misreads such as read 1791, MH92N5380 for MH92JY5389.
  > - fit_temperature takes a floor (min_t).
- **reviewed** `12a8210`: fit the conditional logit on padded arrays; expose the likelihood (+57/-24 lines)
  > The regularisation search in reviewed(11) fits each model nine times per round, in five rounds. The likelihood looped over reads in Python, so one fit of the final model took about ten seconds and a training run would have taken an hour.
  > Every read's candidates are now padded into one array with a mask, so the loss and gradient are a few matrix products. On a check against the loop version, the gradient of the loop loss is zero at the new optimum.
  > nll() gives the held-out likelihood the search compares. fit_temperature() reuses the padded arrays.

## 11 — Train and evaluate: the numbers behind the justification

- **generated** `ec324da`: training and evaluation harness for the matcher (3 files)
- **reviewed** `207139c`: stress tests, strict ties, police-style records in record training (+191/-11 lines)
  > What the first full run exposed:
  > - Every combination scored 100% top-1, partly because ties were broken by candidate order, and candidates arrive in channel order (exact, lookalike, ...). A tie for first place now counts as wrong.
  > - The ordinary test set cannot separate the methods, so two stress tests were added:
  > - Occluded twin: the one character separating two registered near-twins is unreadable, leaving only context to decide. String features alone give 53% (a coin flip); with context, 98-100% and no wrong automatic attributions.
  > - Heavy noise: two extra OCR-style errors on every read.
  > - Typed queries are now ranked under the OCR, typing and mixture channels.
  > - Police records carry no owner or chassis. The record scorer had never seen such records, so all seven police typos went to review at p of about 0.86. About a third of the synthetic training records are now police-style, and all seven are now fixed automatically.
  > - A mistyped policy of an unregistered vehicle was counted as a missed typo. There is nothing to fix it to, so it now counts with the orphans that must be left alone.
- **reviewed** `6278f39`: near-miss negatives, VehicleModel fitting, a fair string-only ablation (+56/-10 lines)
  > Training changes that follow from reviewed(09) and reviewed(10):
  > - The make/model/type likelihood ratios are fitted on training captures only (the true vehicle against three random others) and saved as models/vehicle_model.json.
  > - Synthetic agency records include near misses: an unregistered vehicle whose plate is a keystroke or two from a registered one, sometimes of the same model. Without them the record scorer learned that "same model" settles a match.
  > - The string-only ablation (d) no longer sees context through the none option's best_ctx feature.
  > - The record scorer's temperature has a floor of 0.25. On separable synthetic validation it fell to the 0.05 edge of its range, a scorer sure of itself on records it never saw. A warning now prints whenever a temperature hits the edge.
- **reviewed** `3a08615`: cross-validate by vehicle, with intervals; regularisation chosen on validation (+646/-389 lines)
  > What the first full evaluation showed:
  > - The single 60/20/20 split held 583 test captures. One wrong automatic attribution moves cost per read by 50/583 = 0.086. So the final model's 0.223 against Fellegi-Sunter's 0.166 came down to one capture, and the table could not justify the choice either way.
  > - Now five-fold cross-validation, split by vehicle. Every capture is scored once, by models that never saw its vehicle (4000 test reads), and the channel, colour and make/model models are refitted each round.
  > - Each approach's cost now has a spread over the folds, and its difference from the final model has a 95% interval from a bootstrap that resamples vehicles.
  > - L2 was fixed at 0.05. It squeezed every standardised weight to a similar size, so the context features could outweigh a plate that explained itself (see reviewed(03)). The strength is now chosen per round on validation likelihood, from 1e-5 to 0.1.
  > - Only three models met the stress tests. Every approach is now scored on the same stress reads.
  > - The bake-off ranked the register for every capture. Correctly read plates rank first under every proper measure, so it now ranks the misread captures, where measures differ, plus a sample of correct reads as a check.
  > - Non-plate captures stay out of the OCR noise model.
  > - Unregistered captures are reported by kind (far, near miss, fleet neighbour, not a plate). Every wrong automatic attribution is listed in the report, with its OCR passes and what the camera saw.
- **reviewed** `0fb2bbf`: explain the offsetting string-measure weights; list every wrong attribution (+15/-0 lines)
  > With regularisation chosen on validation (1e-5), the standardised weights of Levenshtein (-1.96), TF-IDF cosine (-1.99) and bigram Jaccard (+3.43) offset each other. The three measure nearly the same thing, so only their combined effect is meaningful. Read alone, a negative weight looks like a bug, so the report now says this, and points to the ablations that do measure what each group adds.
  > The report also lists the final model's three wrong automatic attributions in 4000 test reads, with their OCR passes and what the camera saw. All three are near misses:
  > - HR8VV3360: the OCR merges VV into W, and one pass reads the registered HR8V3360.
  > - WB26SJJ3328: all four passes read the registered WB26SJ3328.
  > - UP49DY8243: read exactly, but attributed to UP49DJY8243, a same-model, same-colour neighbour.
- **reviewed** `fe843e0`: write EVALUATION.md as UTF-8 (+1/-1 lines)
  > On Windows open() defaults to cp1252. The report contains ≥, τ and dashes, so the last step of a ten-minute training run would have raised UnicodeEncodeError there. It is now written as UTF-8. Every JSON file the harness writes is pure ASCII (json.dump's default), so reading them back is safe on any platform.

## 12 — Cleansing engine (rubric item 2)

- **generated** `56f8837`: cleansing engine with nine detectors, audit log, undo, and its evaluation (13 files)
- **reviewed** `52e9cd9`: what the evaluation against ground truth exposed in the cleansing engine (+175/-68 lines)
  > `python -m cleansing.evaluate` scores every issue against ground_truth.json. The first run found the following, and each was fixed.
  > Clones:
  > - Clone false alarms. PB7JY8062 was flagged because two of its sightings "agreed with each other" on colour WHITE, which is the registered colour. Only colours that contradict the register now count as evidence of a second vehicle.
  > - Repaint mistaken for a clone. Read 470 (DL6N5061: register BLACK Maruti, camera SILVER Tata) went to clone review. DL6N5061 had been repainted SILVER. Colour conflicts are now judged against the colour the vehicle most likely has now (the repaint posterior), not the register's.
  > - Missed clone sightings: 1256, 1336, 1011, 1823. The camera misclassified the clone's make (Harrier vs XUV700), or a sighting had an unknown make. Now:
  > - In an impossible journey, the sighting that fits the register worse is the clone.
  > - Once a second vehicle has a profile (make or conflicting colour), its other sightings join it.
  > - A lone sighting that contradicts both make and colour goes to review.
  > - Result: 11 of 12 clone sightings caught automatically and 1 sent to review, where before 7 were caught.
  > Repaints:
  > - Repaints are weighed against a 3% prior that a register colour is stale, up from 1%. At 0.01-0.05 there were no false alarms over 960 vehicles.
  > - The police record's colour is extra evidence, trusted 90%.
  > Unregistered reads:
  > - An ABSTAIN rewrote the recorded plate to a grammar-repaired guess. Read 585 became "GA7HA1297", a plate nobody saw. An abstained read now keeps its text; only its status changes.
  > - The status "junk" is renamed "unreadable". It also covers a real vehicle whose plate the OCR garbled. Schema matcher vocabulary updated to match.
  > Evaluation harness:
  > - It crashed on AUTO colour issues (an eager default indexed empty options).
  > - It expected name and description fixes for policies of unregistered vehicles and duplicates, where no register record exists to compare with.
  > - It settled reviews only once, but settling one can raise another (a confirmed read adds a repaint sighting).
  > Also:
  > - The service loads models/vehicle_model.json (reviewed(09)).
  > After the fixes, on a copy of the data:
  > - first scan: 1010 anomalies;
  > - after 1051 automatic fixes and 38 reviews: 0 anomalies, 45 findings;
  > - 0 OCR misreads corrected wrongly (111 automatically, 30 to review);
  > - a re-scan with nothing changed takes 0.5 s.
- **reviewed** `2a2450b`: apply until nothing new appears; explanations that read correctly (+57/-23 lines)
  > Found by driving the engine through the API (generated(13)) rather than evaluate.py:
  > - After one pass of "apply all automatic fixes", the re-scan showed new automatic fixes. Correcting a policy's plate links the policy to a registered vehicle, and only then can the holder's name be compared with the keeper's. apply() now repeats, up to three rounds, until no new automatic fix appears. An issue is attempted at most once, so a write that keeps failing cannot loop.
  > - Passing the id of a REVIEW issue to apply() did nothing and reported nothing. It now says the issue needs a person's decision, and lists ids that are no longer open.
  > - Read aloud, the explanations said "registered to a ORANGE Tata" and "1 plausible vehicles", and printed UNKNOWN as a make. Fixed the articles and plurals, dropped UNKNOWN, and the register-colour explanation now cites the police record's colour when there is one.
- **reviewed** `0d20f34`: what the first dress rehearsal exposed (+68/-14 lines)
  > rehearse.py passed 21 of 22 checks on the first run and exposed two faults.
  > - **A stopped insurance node still had 42 open issues.** They came from the engine's last copy of that node's data, and a fix to any of them would have failed. A scan now checks nothing from an unreachable source and says so ("withheld"). Without the register it checks nothing at all, because every check compares a record with it.
  > - **A clone's colour was written into the register.**
  > - DL1UA8030 is a white Kia Seltos. A black Harrier/XUV700 clone was seen 70 minutes later 1143 km away. Both clone sightings read the plate exactly, but the context pulled them just under the 0.98 band, so they waited in review.
  > - The clone test only considered decided reads, so it never ran on them.
  > - Accepting the first suggestion of every review then confirmed both as DL1UA8030. They became the vehicle's sightings, and the colour posterior repainted the register black.
  > - Now an exact read of a registered plate that is in doubt only because of the vehicle takes part in the clone test. On this data both sightings are flagged automatically: an impossible journey, and two conflicting sightings that agree with each other.
  > - **Every review now carries the option the engine recommends.** The UI highlights it and the bulk accept uses it, instead of whichever option happened to be first:
  > - for a camera read or a mistyped plate, the most probable option;
  > - for a colour, "apply" when the posterior favours the change;
  > - otherwise the option that changes least.
- **reviewed** `daaffab`: what the retrained matcher exposed in the evaluation (+31/-12 lines)
  > The matcher retrained with fleet neighbours and non-plates (reviewed(03)/(11)) is surer when a read is not the registered vehicle. That showed up three ways in python -m cleansing.evaluate:
  > - **Clone sightings were labelled unregistered.**
  > - The 12 clone sightings read their plate exactly, but every contradicting make and colour now lowers P(registered vehicle) to 0.01-0.2. So the matcher abstains, and the engine labelled such reads "unregistered": 9 wrong automatic changes.
  > - A registered plate read exactly but on the wrong vehicle is a cloned plate, or a camera misjudgement. Those reads now go to the clone test (as in the previous review), which flags 10 of the 12 automatically and sends the rest to a person.
  > - **Real plates misread into a non-plate were labelled unreadable.** 'UP25EUI6087' has an I in its series, now invalid (reviewed(01)). If any OCR pass, after grammar repair, gives a valid plate, the read is an unregistered vehicle with a slightly misread plate, not junk.
  > - **A recommendation that is more likely wrong than right.**
  > - 'DL 9 P 0859' (a policy of an unregistered vehicle) was recommended to become DL96P0819 at probability 0.32.
  > - A vehicle is now recommended only at 0.5 or above, and "not registered" likewise; otherwise the record stays as it is.
  > - Measured against the ground truth, the recommended option is now right for 23 of the 27 reviews. The 4 misses are 50/50 reads, and none of them attributes a read to the wrong vehicle.
  > evaluate.py now records whether each recommendation was right. It also applies the automatic fixes that settling the reviews uncovers, as the UI's two buttons would. With both, the final scan has 0 anomalies, where before two repaints stayed open.
- **reviewed** `0365517`: print a probability that missed the band precisely enough to see it missed (+6/-1 lines)
  > A review card read "The best match, DL8UFF6270, has probability 0.98 ..., below the 0.98 needed". The probability was 0.977. Near the band it is now printed to three places.
- **reviewed** `22ea220`: write CLEANSING.md as UTF-8 (+1/-1 lines)
  > The same Windows issue as EVALUATION.md: the default cp1252 encoding cannot write the report's arrows and dashes.
- also changed by **reviewed(20)** `561e203`: engine.py, source_gateway.py

## 13 — Integration: live data, API v2, Part A views made noise-aware

- **generated** `5fc7ea8`: Part B inside the running mediator: freshness, API v2, noise-aware Part A views (9 files)
- **reviewed** `ecded01`: judge a misread from its read, assess at probable sightings, read-by-id (+49/-4 lines)
  > Found by testing the API and the Part A pages:
  > - Part A's vehicle page for the misread string DL06EC1968 offered "did you mean" from the typed letters alone: REVIEW, DL06FC1968 at 0.76. The Data Quality page decided the same read AUTO at 1.00, because it also had the OCR passes and what the camera saw (a white Honda Activa 6G). suggest() now uses the camera read's own resolution when cameras recorded that string, and says which read it came from.
  > - A registered vehicle that cameras saw only under misread plates had no exact sightings, so Part A answered INSUFFICIENT_EVIDENCE although Part B had attributed a sighting with near certainty. The vehicle view now assesses at the most recent AUTO-attributed probable sighting, multiplies the confidence by that probability, and says so. Once cleansing corrects the read the sighting is exact and this path is not used.
  > - The UI fetched a read's image by listing the 500 most recent reads, so an older read id "had no image". Added GET /api/v2/camera/read/{id}.
  > - Asking the audit log for 3000 rows returned 422 (cap 2000). One full apply writes about 1,100 changes, so a few rounds of apply and undo pass the cap. Raised it to 10000.
- also changed by **reviewed(20)** `561e203`: main.py, mediator.py, partb.py

## 14 — UI: five Part B pages, and Part A pages made noise-aware

- **generated** `70f8ce6`: Part B pages (Plate Match, Data Quality, Camera Reads, Algorithm, Vibe Coding) (9 files)
- **reviewed** `2828bf4`: what clicking through every page in a browser showed (+77/-14 lines)
  > Tested every Part B page with Playwright at 1366x768:
  > - The header's nine tabs overlapped the title. The header now wraps: title on one line, tabs below.
  > - Review cards put their option buttons in the narrow right column; with three vehicle options they ran off the card. Options now sit under the explanation, and the most probable one is highlighted.
  > - A camera review card said only "below the 0.98 needed". It now shows the best match's OCR edits, colour and model verdicts, and P(none).
  > - After reviewed(10) returned every scored candidate, the match table could run to 60 rows. It shows the top 5, with "show all".
  > - "Everything that may name X" opened below the fold, so clicking a plate seemed to do nothing. It now scrolls into view.
  > - Loading a camera read's stored image failed for older reads (see reviewed(13)); it now fetches the read by id.
  > - Added "accept every highlighted suggestion" (with a confirmation) so the review queue can be cleared in the demo after reading the cards. Each is recorded as a decision in the audit log and can be undone.
  > - "1 sightings", and the did-you-mean card now says when it was judged from a camera read.
- **reviewed** `50c7e7b`: the Algorithm page for the cross-validated report; highlight the recommended option (+43/-29 lines)
  > - reviewed(11) changed the evaluation report:
  > - the bake-off ranks misread captures and a sample of correct ones;
  > - every approach meets the stress tests;
  > - each approach's cost has a spread over folds and an interval against the final model.
  > The page read the old keys (a "Top-1 all" column, three stress models) and would have shown blanks. It now shows the protocol (folds, 4000 captures scored once each), the intervals, fleet neighbours not attributed, the chosen regularisation, and the wrong autos under each band policy.
  > - Review cards highlighted the first option that was not "keep", and "accept every highlighted suggestion" took it. In the rehearsal that confirmed two clone sightings as the registered vehicle (see reviewed(12)). Cards now highlight the option the engine recommends, and the bulk accept uses that.
  > - When a node is down, the banner says what was not checked, instead of offering fixes built on stale data.
- **reviewed** `8ac92f6`: show the final model's wrong attributions and why the string weights offset (+11/-1 lines)
  > The Algorithm page now shows what EVALUATION.md does: every wrong automatic attribution of the final model, with its OCR passes and the camera's view, and a note that the three overlapping string measures have offsetting weights (see reviewed(11)). Both are questions the weights table alone invites.
- **reviewed** `ed7edd0`: ask for every scored vehicle, so "show all" shows all (+1/-1 lines)
  > The header said "20 candidates from 960 registered plates", but "show all" listed ten, because the page asked the API for the default top 10. It now asks for up to 100, which covers every candidate the index proposes. The table still opens on the top five.
- also changed by **reviewed(20)** `561e203`: app.jsx

## 15 — Rehearsal: the instructor's insert / delete / modify checks, federated

- **generated** `a6cf141`: dress rehearsal of the evaluation on a local four-process cluster (3 files)
- **reviewed** `de65a1d`: settle reviews with the recommended option; count every scored vehicle (+6/-6 lines)
  > - The first run accepted each review's first option that was not "keep". That is how the clone's colour reached the register (reviewed(12)), so the rehearsal now takes the engine's recommended option, as the UI does. So do the insert-policy and register-colour checks when their issue lands in review.
  > - "10 vehicles scored" reported the length of the top-10 list. It now counts candidate_plates, every vehicle the scorer actually ranked.
  > Second run: 22 of 22 checks passed in 105 s. The insurance node going down now withholds its checks instead of proposing fixes from stale data.
- **reviewed** `37ea1c6`: never let a console character stop the rehearsal (+6/-0 lines)
  > The rehearsal prints OCR passes as evidence. They can hold characters a Windows (cp1252) console cannot show: one of the team's photos read '一'. stdout and stderr now replace such characters instead of raising mid-run.

## 16 — README, Part B report, packaging

- **generated** `7d06432`: README with the run process, the Part B report, reset and requirements (26 files)
- **reviewed** `585bca5`: say where the zip unpacks on Windows (+3/-2 lines)
  > Windows' "Extract All" puts the zip's IIA-Part-B folder inside another folder named after the zip, so the path in the first-run steps was one level off. The README now says to unzip anywhere and cd into IIA-Part-B\mediator.
- also changed by **reviewed(21)** `9d6c81f`: README.md
- also changed by **reviewed(21)** `0723725`: README.md
- also changed by **reviewed(21)** `2055a91`: README.md
- also changed by **reviewed(20)** `561e203`: README.md

## 17 — Phase 3 data: related tables in every agency database, and the documents

- **generated** `9ba412a`: Phase 3 data - every agency database expanded to 5-8 related tables, plus the documents each agency holds (9 files)
- also changed by **reviewed(19)** `b926b49`: people.py

## 18 — Query pushdown at the nodes: /context and /search

- **generated** `5901200`: query pushdown at the nodes - /context discovers context inside each database, /search ranks its documents (3 files)
- **reviewed** `af81ec2`: node fixes found by testing the pushdown end to end (+75/-16 lines)
  > - name matching compared whole strings, so "Siddharth Prasad" matched "Siddharth Sharma" (0.9+ from the shared prefix) and person keys pulled strangers into the context; names are now compared first name to first name and surname to surname, initials and surname-first order allowed, Mohd./Md. expanded
  > - "UNKNOWN" (a hit-and-run's offending vehicle) passed as a plate and joined every hit-and-run FIR to every other; a plate key now needs a digit
  > - an insurer's police-report reference ("FIR No. 4481/2025, PS ...") can be anchored by case number and year (fir_ref)
  > - selection sub-queries ship only the plates of the matching rows (keys_only, nearest_keys), not the rows the walk reached: the semi-join was shipping more than it saved
  > - /health reports the agency's register and the local instance id; the dashboard opens on the register and has a table menu for the new tables

## 19 — The mediator's half: questions, rounds, entity matching, documents

- **generated** `c73427a`: the mediator's half - questions by Ripple Down Rules, federated rounds, entity matching, document integration (8 files)
- **reviewed** `b926b49`: mediator fixes found by testing questions, documents and the evaluation (+118/-44 lines)
  > - the tokenizer split "i10" into "i" + "10" and "B-604" into "B" + "604"; letters-then-digits and block-house tokens are tried first. "Rs" with no amount was read as money; "#533" lost its house marker; "T2-503" and "305/T4" (tower and flat) were not elementised
  > - rule conditions held Python sets, which broke the /rdr listing; they use the operators "empty" / "notempty" instead
  > - a news report rarely prints the plate, so accident reports about a vehicle in the answer were left unverified; a document with no key is now attached when it describes the same model, at a place where that vehicle had an event, within a week of it
  > - an FIR narrative names two vehicles; the description check now compares every model a document mentions
  > - the time window bound to the whole question ("pending challans of vehicles stolen in 2026" filtered the challans by 2026 too); it now binds to the intent it follows
  > - a selection on FIRs had no plate column to restrict; with no date or place, thefts and accidents are selected on fir_vehicle, which a semi-join can restrict
  > - gender guessing drew a random number only for unknown names, so the rest of the data depended on Faker's name lists; it is now deterministic
  > - example questions are chosen from the data (an accident with two vehicles first), so every example has an answer
- **reviewed** `299f411`: attach a document by its description only when it cites no key at all (+6/-2 lines)
  > - reviewing the documents attached with no plate showed a recovery memo for FIR/2019/2418 and an FIR narrative for FIR/2026/3192 attached to DL53H1565, an Alto K10 with a parking challan at the same place that week: both cite an FIR the context does not hold, so they are about another vehicle
  > - the keyless rule now needs a document with no plate, partial plate, FIR, claim, challan, policy or read number; news reports and social posts still qualify
  > - on the 60 evaluation seeds, keyless attachments go from 9 to 4 and the precision of the integrated documents from 95.5% to 98.3%; the rankings are unchanged
- also changed by **reviewed(20)** `561e203`: api.py, federation.py

## 20 — Phase 3 in the running mediator: pages, build, rehearsal

- **generated** `01361df`: Phase 3 in the running mediator - pages, build, rehearsal checks (9 files)
- **reviewed** `561e203`: the first Dashboard load no longer waits for Part B's warm-up; a stalled tunnel batch is retried (+140/-32 lines)
  > Found in our practice run, with the insurance node behind a Pinggy tunnel: the Dashboard sat on "Assessing every vehicle across the agencies..." for a long time, and then said insurance could not be fetched while the Federation tab showed it answering.
  > - the Dashboard's freshness check waited for Part B's start-up warm-up (resolving all 2043 camera reads, which holds the cleansing engine), and the warm-up's pure-Python matching starved every other request of the interpreter lock: the first load took 21 s with a simulated 1 s tunnel (Part B's code took the same), and 17 s with every source local
  > - the freshness checks (Part A's and Part B's) are skipped while the warm-up scans, since it loaded every source a moment before; Phase 3 skips Part B's extra anchors then instead of waiting; and the warm-up pauses 20 ms before each read while a Dashboard, Phase 3, plate-match or status request is being served: the first load now takes 3.4 s over the simulated tunnel, 2.2 s locally
  > - Phase 3's node processes on this laptop start after the warm-up, one at a time, instead of five at once at start-up; a Phase 3 page used earlier starts the node it needs
  > - one stalled batch (a /fetch over 10 s) marked the agency unavailable for the whole page; a failed chunk now gets one more try with a 25 s deadline, skipping a breaker its sibling chunks may have just tripped. With two chunks stalled 12 s, Part B's code showed the warning and this shows the page. The breaker needs three failures in a row instead of two, the version probe allows 8 s instead of 5, and the Dashboard asks once more before it shows the warning
  > - .env is loaded before the node client reads its settings, so NODE_READ_TIMEOUT and the others in .env now take effect
  > - the Federation tab showed 4153 rows for insurance, the total of all seven tables; it shows the mapped table's rows again (motor_policy, 1063)

## 21 — Evaluation, the Phase 3 report and the run instructions

- **generated** `81cd5ae`: Phase 3 evaluation, the written report and the run instructions (14 files)
- **reviewed** `9d6c81f`: point the report at the vibe record; every commit since Part B (+13/-4 lines)
  > - section 8 of PHASE3_REPORT.md listed git log from b3802e9, which leaves out our own team: commit; it now starts at the last Part B commit (339edb9)
  > - the report and the READMEs now say where the same record is kept without .git: vibe/prompts, vibe/generated and vibe/CHANGES.md
- **reviewed** `0723725`: evaluation re-run after the document fix; the report says where the truth file goes (+40/-34 lines)
  > - EVALUATION.md and evaluation.json re-run: integrated documents 98.3% relevant, 4 attached with no key; timings move with the machine's load (the million-challan lookup 1.4 ms, reading the table 2.0 s)
  > - PHASE3_REPORT.md and README.md carry those numbers, a real keyless example (a news report tied to FIR/2026/6853 for UP 8 TJF 2343) in place of an invented one, and the RTO's 31 Grand i10 Nios
  > - "never shipped" said more than it meant: gt_phase3.json is in the project zip for the evaluation, but no node gets it and no question is answered from it
  > - the README names the Phase 3 zip, IIA-Part-C.zip
- **reviewed** `2055a91`: the Part A and Part B demo figures checked again on a fresh unzip (+15/-9 lines)
  > - the 12 sample-photo vehicles registered before Phase 3 changed some figures the README quoted from Part B: the linkage index now has 1202 marks (1042 known), and INSUFFICIENT_EVIDENCE goes from 71 to 14, of which 12 are those vehicles (no insurer or police record holds them)
  > - with WHITE / Honda / Activa 6G, DL06FC1968 now scores 97.98%, just under the 98% AUTO bar, so the demo adds the body type Motorcycle (AUTO, 99%)
  > - the cleansing counts depend on today's date (A6 flags policies still labelled Active after their cover ended): 1030 anomalies, about 1086 automatic and 28 reviews on 18 Nov; the README says so instead of quoting Part B's 1007
  > - the photo-insert check used TN-87-C-5106, which is now registered; it now removes that vehicle, matches the photo (ABSTAIN), adds it back and matches again (AUTO)
- also changed by **reviewed(20)** `561e203`: README.md
