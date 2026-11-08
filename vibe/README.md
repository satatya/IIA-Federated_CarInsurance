# Vibe-coding record (Part B rubric item 3, Phase 3 rubric item 4)

Part B was built by prompting an AI coding assistant (Claude) module by module.
This folder is the evidence the instructor asked for: the prompt, the code it
generated, and what we changed afterwards.

**How the record was made**

1. For each module we wrote the prompt first, in `prompts/NN-<module>.md`.
2. The assistant generated the module from that prompt. The output was committed
   to git **unchanged**, with a commit message starting `generated(NN)`. A copy
   of the files as generated is kept in `generated/NN-<module>/`.
3. We ran the module, tested it against the data and reviewed it. Every change
   after that is a separate commit starting `reviewed(NN)`. Its message says what
   was wrong and why it was changed.
4. `CHANGES.md` lists every reviewed change with its reason and the diff. The
   **Vibe coding** page in the mediator shows the same thing side by side: the
   prompt, then the generated code, then the highlighted changes.

**Replaying the history from git**

```
git log --oneline                     # every generated(NN) / reviewed(NN) commit
git show <commit>                     # one change in full
git diff <generated> <final> -- path  # everything changed in one module
```

`prompts/00-team-request.md` is the request that started Part B, in our own
words. `prompts/00-plan.md` is the design the module prompts were written from.

**Phase 3 (Part C)**

Phase 3 follows the same record, steps 17 to 21. The request was one message
plus our answers to the assistant's questions, summarised in
`prompts/00-request-phase3.md`; the exact messages and uploads are in the
Claude chat history. There was no separate prompt per step, so
`prompts/17-*.md` to `21-*.md` give the scope of each step instead. The
generated files are in `generated/17-*` to `generated/21-*`, and the two
`reviewed(18)` / `reviewed(19)` commits hold what testing changed. The Vibe
Coding tab stays hidden at our request; `CHANGES.md` and `git log` show the
same record.
