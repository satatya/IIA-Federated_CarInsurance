# 00 — The request that started Phase 3 (Part C)

Phase 3 was asked for in one message (7 Nov 2026), followed by our answers
to the assistant's design questions. The exact messages, with the uploads (the
Part B repository, the Week 8 and Week 9 slides), are in the Claude chat
history. Here the instructor's feedback is quoted as we passed it on; the
rubric is as we recorded it in our plan.

## The instructor's feedback on Part B

> expand the databases...now each db has 1 table only, sir wants multiple
> tables with multiple correlations within itself

> Distributed databases should be handling the query on their end and should
> pass the query results to the mediator instead of mediator handling all the
> query data because there could be millions of records in the distributed
> databases

## The rubric (10 marks)

1. Each database has at least 4-5 tables, with entity information spread
   across them and joined by FK-PK. (2)
2. Discover context from the query results and beyond, across databases,
   through the FK-PK relationships. The databases run on different machines,
   the user's (sub)query is federated to them, each database discovers its
   own context, and the accumulated context stays highly related to the
   query. (3)
3. Use that context to search the unstructured data most related to it, and
   integrate what is found. (3)
4. Show the prompts, the generated code and the modified code. (2)

Use the most suitable material from the lectures: Week 8 (Ripple Down Rules)
and Week 9 (entity matching and relationship discovery).

## Our answers to the design questions

- **Which unstructured data:** FIR narratives, claim and surveyor notes,
  scanned PDFs and photos, news and social posts. And: *"I dont know if it
  was part of this but some groups also included chalaan and pending of it
  etc, if possible try to include such minute details as well"*.
- **How a question is asked:** a natural-language question box and a form.
- **Machines:** camera and MoT become nodes on the mediator laptop; RTO,
  insurance and police stay on the teammates' laptops.
- **The Vibe Coding tab:** *"Keep it hidden, I will show the vibe coding part
  as my chat log history of this claude...I will show how my prompts and
  uploads etc and what changes I made on my end as well, so dont uncomment,
  the vibe coding tab looks odd"*.

## Our own change before Phase 3

We commented out the Vibe Coding tab and its route in
`mediator/static/app.jsx` ourselves, and registered the vehicles of our sample
photos. That is the `team:` commit (8ce96cd).

There was no separate prompt per Phase 3 step. The assistant wrote a plan
from this request, and split the work into steps 17 to 21; the files
`17-*.md` to `21-*.md` give the scope of each step.
