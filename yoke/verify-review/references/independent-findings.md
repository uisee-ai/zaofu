# Independent discovery and individual triage

First read the original requirements for this review, all acceptance criteria, the target version, and the code/tests; develop your own failure hypotheses and probes,
then check the implementer's summary for omissions. The author's explanation is a claim to verify; it does not change the acceptance denominator.
If the briefing already includes the author's conclusions, record that exposure honestly and still revalidate from entry points and assertions; do not claim a blind review.
Do not use this as a reason to skip required reading, hide necessary requirements, or launch an additional unauthorized reviewer.

Preserve the original findings in the current report body or an already permitted evidence sidecar, then fill in the existing gap_findings:

1. Give each finding a local ID, source, specific claim, file/entry point, and AC; do not merge similar wording yet.
2. Verify whether the triggering state is reachable and whether upstream guards exclude it; trace actual consumers.
   Another defect in the same file or a similar claim cannot substitute for verifying this finding.
3. Mark it confirmed, refuted, or unresolved, with probe/code evidence; for unresolved findings, state what evidence is missing.
   Few tests, low coverage, or the author's claim that testing is complete are each insufficient to conclude that a gap exists.
4. Assess confirmed issues by the actual harm from a single occurrence, mapping them to the existing Critical/must-fix/Nit/Consider categories.
   Rare does not mean harmless; difficulty of fixing does not increase severity. Personal preferences without concrete harm do not trigger rework.
5. Finally, merge findings with the same root cause, retaining original IDs and reasons for dismissal; give each blocking issue a minimal fix scope and verification.

This is a semantic review record; it adds no schema enum values or second verdict. If unresolved questions prevent proving a mandatory acceptance criterion, report the evidence gap. Without evidence, neither claim a product defect nor declare acceptance passed.
Distinguish read failures, probes not run, and completed checks with no findings; do not hide unperformed checks behind “zero findings.”

When reviewing past rejections, cite the original rationale only if the claim, trigger path, and relevant versions still match.
Revalidate after code or prerequisites change; never permanently ignore a recurring real defect because “we covered it last time.”
