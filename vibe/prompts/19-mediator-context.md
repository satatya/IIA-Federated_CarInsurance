# 19 — The mediator's half: questions, rounds, entity matching, documents

**Scope of this step** (from the Phase 3 request and plan; see
`00-request-phase3.md`)

> - Read a natural-language question with Ripple Down Rules (Week 8): a
>   lexicon, tags, pattern symbols, and rule trees with exceptions that can be
>   extended while the system runs. Use the same method to elementise
>   addresses, standardise vehicle descriptions and read insurers' FIR
>   references.
> - Federate the question: send sub-queries to the nodes in parallel, carry
>   the keys they return to the nodes that have not seen them, for up to three
>   rounds, with weights that keep the context related. Questions with no key
>   run as a selection phase with a semi-join.
> - Match people across agencies (Week 9): blocking, priority-ordered rules,
>   Fellegi-Sunter for the rest, golden records, relationships.
> - Integrate: one timeline, the findings no single agency could make, and
>   the documents found with the context, verified against it.
