# 15 — Rehearsal: the instructor's insert / delete / modify checks, federated

**Prompt given to the assistant**

> Write `mediator/rehearse.py`: a dress rehearsal of the evaluation that one
> laptop can run before demo day. It must use the real federated setup, not a
> shortcut:
>
> - Unzip the three node bundles from `dist/` into a temporary folder.
> - Start each node with its own write token on its own port.
> - Start the mediator from a copy of this folder, its `.env` pointing at the
>   nodes.
> - Nothing in the real databases changes.
>
> Then run every check the instructor can ask for, each reported PASS or FAIL
> with the evidence:
>
> 1. Federation: three remote nodes answering, one build id.
> 2. A misread plate, typed with what the camera saw: the true vehicle ranks
>    first.
> 3. The same read's image: OCR, then the true vehicle.
> 4. Vice versa: the vehicle's page lists that read as an approximate sighting.
> 5. Cleansing:
>    - scan, apply every automatic fix, accept the highlighted review options;
>    - re-scan finds no anomaly;
>    - a fix really reached a node (read it back from the node).
> 6. Insert a mistyped policy on the insurance node, as the teammate would on
>    the dashboard. The mediator notices without a restart, proposes the right
>    plate, and the fix lands on the node.
> 7. Modify a register colour on the RTO node. The camera sightings contradict
>    it, and cleansing proposes the colour the cameras saw.
> 8. Delete a registered vehicle on the RTO node. Its plate stops resolving, and
>    its corrected reads are re-examined.
> 9. Insert a noisy camera read with context. Cleansing proposes the true
>    vehicle.
> 10. Undo a fix. The node row returns to its old value.
> 11. Stop the insurance node. The mediator abstains rather than guess, and
>     recovers when the node returns.
>
> Exit non-zero if anything fails, and always stop every process it started.
