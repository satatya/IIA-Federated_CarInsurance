# 18 — Query pushdown at the nodes: /context and /search

**Scope of this step** (from the Phase 3 request and plan; see
`00-request-phase3.md`)

> Each node handles the query on its own database and returns only the
> results, never a table.
>
> - `POST /context`: anchors (plates, FIR and claim numbers, names, phones,
>   filters) become indexed SQL on the node's own tables; the node discovers
>   its FK-PK graph itself (declared keys, plus inclusion dependencies for the
>   Part A registers), walks it outwards with relevance decaying per hop, and
>   returns the related rows and the keys in them that mean something in
>   another database.
> - Keep the context related to the query: thresholds, a fan-out cap, and
>   summaries of what was not shipped.
> - Index plate columns so a lookup stays a B-tree search with millions of
>   rows.
> - `POST /search`: each node indexes its own documents (BM25 with prefix
>   filtering, the keys found in the text, approximate plate matching for OCR
>   errors) and returns its top candidates as snippets.
