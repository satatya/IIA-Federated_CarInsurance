# 17 — Phase 3 data: related tables in every agency database, and the documents

**Scope of this step** (from the Phase 3 request and plan; see
`00-request-phase3.md`)

> Expand every agency database to several related tables, joined by FK-PK,
> without changing a row of the Part A registers, so Parts A and B answer
> exactly as before.
>
> - Derive the new tables from the built data so they agree with it: owners
>   and ownership, loans, policies and claims, FIRs with their vehicles and
>   parties, challans paid and pending, camera captures and alerts,
>   inspections, defects and certificates.
> - People are written differently by each agency (name spellings, address
>   styles, phone formats); keep the truth in `gt_phase3.json`, never shipped.
> - Inject the disagreements Phase 3 must find, and record them.
> - The vehicles of our sample photos are real plates: give them a
>   registration detail and nothing else.
> - Write the documents each agency would hold, in the voice of whoever writes
>   them: FIR narratives and scanned FIR copies, e-challan notices, claim and
>   surveyor notes, letters, photos of plates, RTO forms, hotlist alerts,
>   failed-test slips, news and social posts. Scans are image-only PDFs read
>   back by OCR.
