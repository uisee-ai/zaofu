# Review cumulative changes across an Epic or batch

Pin the Goal or requirement version, task set, baseline for each task, and
final integrated version. Deduplicate overlapping ranges and review merge
conflict resolutions separately. If attribution is unclear, narrow the
claim. Avoid attributing the entire HEAD diff to the Epic. Reuse acceptance
reports, event and store projections, and required sidecars. Keep canonical
state unchanged.

Choose checks based on actual risks and explicitly list unreviewed areas.

- Verify final evidence for every mandatory AC, including real entry points
  across tasks, protocols, and resulting state after failures.
- Look for dependency cycles, cross-layer calls, duplicate implementations,
  and conflicting interpretations of the same rule introduced across tasks.
- Review each file's overall responsibilities and growth. Use line counts
  and churn to guide inspection. Neither metric establishes a design flaw.
- Compare the original intent and actual behavior in both directions. Keep
  the decision and version for approved deviations to avoid flagging them
  repeatedly.

Verify each finding against the original code, tests, tasks, or events.
Record both the immediate response and the prevention decision.

| Current response | Prevention |
| --- | --- |
| Fix, defer, or accept. Include evidence, owner, and conditions for revisiting. | Identify changes to the source or contract, task slicing, verification method, or mechanical constraint. A process change may be unnecessary. |

Review each action from the previous retrospective. Provide evidence of
implementation, evidence that it remains incomplete, or an explicit
“no evidence found” finding. Missing evidence cannot establish inaction.
Never invent statistics without sources. Prioritize recurring problems and
costly one-off incidents. Avoid automatically turning occasional low-impact
issues into general Skills.

Give the rationale and impact for proposed specification changes, ADRs,
or additional tasks. Respect existing approval boundaries. An implemented
fix cannot retroactively establish the original requirement. Leave
unauthorized product deviations unaccepted.

Keep Candidate Verify in place. Do not ask the Thin Judge to explore code.
Never mark an Epic or Task done automatically. State the gaps when existing
reports cannot prove completion. Report actual product benefits separately
from checks of the method and its integration.
