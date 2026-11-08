"""
Phase 3 (Part C): context discovery across distributed databases, and the
integration of unstructured data with structured query results.

    lexicon     reference data shared by the generator and the RDR rules
    people      person identities and how each agency writes them down
    schema      the extra tables of each agency database (FK-PK inside each)
    expand      fills those tables from the existing build, plus ground truth
    corpus      the unstructured documents each agency (and the web) holds
    build       one command that does all of it and re-packages the nodes

    rdr         Ripple Down Rules (Week 8): normalise composite attributes
    nlq         a natural-language question -> a structured seed, by RDR
    entity      cross-database entity matching (Week 9 rules + Fellegi-Sunter)
    federation  the mediator side of pushdown: federate, accumulate context
    documents   verify and integrate the documents the nodes return
    evaluate    measured evidence for the Phase 3 report
"""
