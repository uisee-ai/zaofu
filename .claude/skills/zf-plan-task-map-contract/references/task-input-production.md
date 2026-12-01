# Producing task input slices and reviewing counterexamples

This is a production method for the existing Task / Plan Package contract; it neither adds a Task schema nor authorizes changes to approved versions.

1. Reconcile all original materials, binding clauses, exceptions, shared rules, dependency interfaces, and image pages/states/positions to source versions and locations. The source inventory and coverage ledger must include more than summaries; exclusions need reasons, and unknowns must not be marked as covered.
2. Generate one owned partition using the exact IDs in the Task Map; put cross-task constraints in shared and state consumer obligations. Preserve acceptance criterion IDs, source_ref, image_ref, and interface error semantics. Copying IDs alone does not establish semantic completeness.
3. Preserve the complete original artifacts and matrix. Impl / Task Verify selections must reference only ports that actually exist in the approved package; Candidate Verify, task integration review, and Goal Judge retain their respective profiles. Do not invent a generic judge selection.
   Ports using `task_input_policy` may explicitly declare `candidate_paths`: Candidate must read shared + candidate_paths;
   otherwise, retain the full text. Include all acceptance behaviors, exceptions, cross-task interfaces, commands, sources, and evidence obligations.
   Only pure implementation steps may be excluded; trimming must not hide failure conditions. Critic must reconcile each item against the original materials
   and record reasons for exclusions; mechanical path validation does not prove semantic completeness. The global contract, target, and complete acceptance matrix must still be consumed.
4. Before freezing, list the shared / owned paths actually selected by Impl / Task Verify, why each is necessary, reasons for exclusions, and the pinned versions and precisely authorized read locations of the complete sources. Record this in the existing rationale/input body or artifact description; do not add fields. Map port names to relative JSON files and run `zf plan inspect-inputs --bundle bundle.json --task T1`. Continue using next_offset; explain or fix missing materials, unknown references, duplicate/extra slices, and dependency errors. Byte and page counts are only review signals for checking duplication and applicability, not admission thresholds or grounds for automatic trimming. Preflight neither approves the Plan nor modifies the original files.
5. Critic must independently reconcile shared + owned against the original materials, explaining item by item whether exceptions, shared rules, image states, dependencies, and acceptance responsibilities are preserved. Existing references, valid structure, or a clean preflight do not prove semantic completeness.

Task partitions must not contain only `complete_input_ref` and summaries from the author's directory while leaving the actual body in unbound files.
A path appearing in `artifact_refs` does not prove it is included in the downstream Plan Package or authorized manifest.
Put the complete text of the clauses, exceptions, use cases, and dependency interfaces required by this consumer in the port's `shared` / `tasks[].body`;
the complete sources and global matrix must remain in bound authoritative artifacts and be precisely retrievable. Large ports may be delivered through the existing
`plan_ports`'s `{logical_name, ref, sha256}` descriptor to avoid embedding duplicate content in the result body.
Do not raise the result size limit or trim the body. Author scripts and intermediate artifacts must use relative paths within the assigned workdir;
write final results only to the scratch location explicitly authorized by the briefing. Do not generate artifacts using scripts in global /tmp, output paths
constructed from bare project-root path variables, or changes to host protections; if a valid command is still denied, retain the receipt and use the controlled issue path. Before submission, check the formally migrated artifacts and the paths actually selected downstream:

The handoff is valid only if the complete body and references to the same versions remain readable outside the author's working directory.

Here, “complete” is determined by this consumer's applicable obligations, not the full text of upstream tasks. A counterexample is copying every upstream task's
`{contract: deepcopy(producer_task), context: producer_pipeline_context}` into the new owned partition by default:
the producer's old AC, implementation commands, and execution identity do not thereby become this consumer's obligations. Deliver the interface text actually consumed,
its version, and references to published outputs/verification, preserving applicable errors, UNKNOWN, lifecycle requirements, and the direct caller's verification responsibilities;
for example, consume T0's inventory v1 interface and 409 error semantics instead of copying T0's entire implementation contract. The complete upstream contract must remain
pinned to a version and retrievable through authorized means; this counterexample must not be used to remove exceptions, image states, sources/AC, or verification text that this consumer actually needs.

Example input fragment (free-form body fields are input material and cannot replace the canonical Task contract):

```json
{
  "schema_version": "task-scoped-plan-input.v1",
  "shared": {
    "protocol": "Inventory interface v1; record the operator and original value for every change",
    "source_refs": ["source.md#shared"]
  },
  "tasks": [{
    "task_id": "T1",
    "body": {
      "acceptance_ids": ["AC-1"],
      "source_refs": ["source.md#retry", "api.md#version"],
      "image_refs": ["stock.png#empty"],
      "behavior": "Authorized users submit stock withdrawals",
      "exception": "Duplicate requests return the first result without deducting stock again",
      "dependency": "Consume T0's v1 interface; return 409 on version conflicts",
      "image_state": "When inventory is empty, show a restock entry point and do not show the stock withdrawal button"
    }
  }]
}
```

Independent offline evaluation:

- `PYTHONPATH=src python scripts/eval-context-inputs.py prepare --output /tmp/zf-context-eval-<UTC>/`
  Generate 100 Task fragments, a producer bundle, five sets of anonymized materials in blind.json, and a separate grader.json.
- Reviewer receives only blind.json and must not see the grader. Four counterexample sets retain AC/source IDs but respectively omit exceptions, shared rules, image states, and dependency text; one additional set serves as the complete control.
- Return cases/findings bound to evaluation_digest, including task_id, category, source_ref, an exact source_quote, and explanation.
- `... score --grader <grader.json> --findings <findings.json>` scores only explicit findings and evidence bindings, reporting missed findings/false positives; it does not infer semantics from keywords and is not a model qualification or Plan admission check. Actual reviews must also record provider/model/session, independence, raw output, and human spot checks.
- `... benchmark` measures only the time and bytes required for host snapshot/navigation construction and pagination preparation. It does not call the Provider, generate worker body-read receipts, or prove token savings.

`... retrieval --tasks 100` / `--tasks 1000` reconcile all Task/AC, sources, and image locations for Impl/Task Verify/Candidate against an independent expected set; report missing, incorrect, and duplicate items, completeness, precision/recall, and cumulative output. A nonempty result does not prove a query passed; complete reference results require traversing every cursor page. List natural-language body queries separately as unsupported and exclude them from the exact-location denominator. It does not call the Provider.

The v2 pages of `artifact index` use `sources[item.source]` to resolve sources, and item.navigation stores field/section locations. Each page carries its own required source metadata; read commands still use the parent authorization selector. When encountering `navigation_complete=false`, check the pinned original text; a missed match does not mean there is no requirement. The directory does not generate mandatory-read receipts.

## Cross-Version Critic: Completeness-First, On-Demand Input

- A new rework manifest may bind identical large fields in two previous-version candidates to one mandatory full-text read:
  `access_scope.read_equivalents` records the original paths, equivalent source/digest/path, and content summary.
  Use that location to read the first full text, then read all fields unique to the second; this is neither a semantic summary nor reuse of an old approval.
  Do not rewrite the original artifacts or change inputs for attempts already run. Producers should prefer ref/digest
  descriptors from `plan_ports` to avoid repeatedly embedding large matrices in reports and control results.

- First reconcile sources, declared tasks, acceptance criteria, and coverage disposition; one source may map to multiple tasks.
  Keep reasons for exclusions or deferred decisions. Mechanically check IDs, references, and current versions; an independent Critic still judges omissions, exceptions, and visual semantics.
- Compare actual changes between the old and new Task Maps, adding prerequisites and downstream tasks according to declared dependencies. Use full input for shared/global changes, task-set changes,
  uncertain dependencies, or impact scope that cannot be established. A keyword miss is not proof of irrelevance.
- The current Critic's mandatory reads include authoritative requirements, the complete Task Map, the source index/coverage ledger/visual inventory, the pinned matrix,
  and old and new task-scoped partitions and shared original text for the affected closure. Previous conclusions and structured diffs are navigation aids only;
  approval is prohibited without sources, acceptance mappings, or evidence of complete reads for this attempt.
- Prefer exact relationships, verifying sources and locations page by page; `navigation_complete=false`, broken pages, lack of authorization, and empty query results
  never establish that no requirements exist. Return to the bound full original text or request supplemental material through the controlled process. Images require actual visual evidence;
  if relevance or consumption cannot currently be established, fall back to full text and normal visual review. OCR or an image name does not count as viewing an image.
- Independently check counterexamples against both full and scoped inputs: exceptions, shared rules, unchanged dependencies, image states, and cross-task responsibilities.
  Report omissions, false positives, read/version evidence, and model evidence. Old receipts do not replace current reads; after compaction, do not claim
  the model necessarily retains the full text. Byte savings do not establish equivalent semantic quality.
