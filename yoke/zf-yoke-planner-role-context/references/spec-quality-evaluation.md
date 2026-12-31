# Spec Quality Evaluation Protocol

Use when evaluating or calibrating planning/specification authoring methods:

1. **Separate three evidence classes**:
   - **Authoring traceability**: Every mandatory requirement clause maps cleanly to a concrete spec location and AC (`covered` | `partial` | `missing` | `conflict`).
   - **Fresh-context handoff**: An independent reader/implementer with only the frozen requirement and spec (zero author chat history) can restate ownership, order, failure invariants, and decisions without hidden assumptions.
   - **Executable outcome**: Downstream implementation/verification passes against independent checks without spec ambiguity.
2. **Fair paired comparison**: Hold inputs, model/effort, and rubric constant across arms; evaluate against frozen snapshots without leaking hidden oracles or self-grading.
3. **Calibration & reporting**: Calibrate reviewers with known positive/negative counterexamples, cite exact source positions and minimal counterexamples for gaps, and distinguish bounded handoff experiments from formal product acceptance.
