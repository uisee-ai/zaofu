# Workflow Start Planning Details

## Intake, Entrypoints & Scope Classification

- **Kanban vs Channel**: Kanban assesses the user's ask directly (Issues/bounded fixes need no forced PRD; tracking-only skips execution options). Channel turns confirmed PRDs into deliveries only on explicit Owner intent, keeping current Leader identity/revision, PRD ref/digest/revision, and separate approval gates (`PRD ready` != config approval != run approval).
- **`auto` Classification**: Keyword hints from `flow intake/classify --kind auto` are proposals only; resolve ambiguity semantically (handle negations/quotes/mixed intents cleanly) or keep blocked with a clarifying question. Reuse existing valid Requirement revisions and Synthesis results.
- **Registered Controllers vs Generic Flows**: Do not invent topologies outside `zf workflow routes`. When selecting a registered full controller (e.g., V5), bind `controller_id` + `controller_digest`, supply real verification commands, preserve blocking gates/lifecycle/budgets, and record `parameters.approval_requirements` (`{"plan":"required|not_requested","source_quotes":[...]}`). For missing source files on chat-origin confirmed Requirements with valid `task_input_binding`, clarify concrete checks instead of re-asking how to install the controller.
- **`bounded-agent-v1`**: Valid only when exposed in the active catalog for `artifact_delivery` (`agent-execute.result`), distinct `executor_role` / `verifier_role`, disabled provider subagents, and explicit limits; never propose for source code edits.
- **Simple code tasks (`light`)**: Prefer `light` when acceptance, single-writer scope, dependencies, and catalog availability are explicit; never judge solely by file count/keywords or silently downgrade a whole Channel PRD.

## Preparation Recovery & Git Baseline

- `ready` confirms the Requirement, not an assembled YAML or running workflow. For `preparation_blocked`/`failed`, fix the root cause (never mint duplicate Tasks/fake revisions) and rerun `zf workflow prepare --request ID --retry-failed`.
- When an initial Git commit is needed before delivery, exclude datasets/generated state/`state_dir`, preview with `zf project git-baseline --root ROOT --paths-file FILES.json --exclude dataset`, review hashes, and apply via exact manifest without `git add -A`.

## Budget Feasibility Check

- Before recommending execution, audit per-operation and run limits (including cache reads and metered costs, plus idle/liveness vs active deadlines so recovery fits inside budget). Never fabricate affordability or raise failed-run budgets in place — create a bounded config revision on a new linked Run when evidence justifies it.

## Post-Readiness Channel Start Authorization

- Only when Owner explicitly instructs starting a confirmed (`readiness_verdict=ready`, `implementation_start=false`) Channel PRD, emit a fresh proposal with `authorize_channel_execution: true` and explicit option text ("授权并启动此 Task"), respecting current Leader/PRD bindings and `channel.workflow.start` permission.
