# Vibe-coding record (rubric item 3)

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
