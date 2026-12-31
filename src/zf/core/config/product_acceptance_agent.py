"""Opt-in independent Reader for the existing post-Verify discovery gate."""

PRODUCT_AGENT = "product-acceptance"

PLAN_METHOD = (
    "Declare product_acceptance_spec.independent_checks as a single JSON object (never an array) "
    "with entrypoint_id, journey_id (mandatory), "
    "modules (ordered distinct components), resource_scope (tenant or process), "
    "metric, p95_budget_ms and min_samples (at least 3) from approved requirements. "
    "Read the current bound requirement_spec_ref including clarification_answers. Use the exact "
    "owner-approved p95_budget_ms for the mandatory journey, even if the original intake predates it. "
    "For a web journey include browser_url and visible_result (an observable final UI marker) "
    "for the real user-facing origin. For a non-browser product with no UI assertions, "
    "supply browser_not_applicable with the concrete reason. Never change targets or budgets "
    "to match a measurement. Resolve unknown targets before admission. "
    "Add independent_checks.boundary_cases, a nonempty list covering every mandatory Task Map criterion. "
    "Each row has exactly case_id (unique short slug), acceptance_refs ([{task_id, acceptance_id}]), "
    "input (a concrete counterexample as text) and expected (a compact exact observable string). "
    "Group related criteria when one case actually tests them. Use discriminating inputs beyond happy paths. "
    "For ordering compare adjacent values at the finest supported precision in both input orders and test "
    "true ties independently on every declared surface. For UTC timestamps include distinct microseconds "
    "within one millisecond when supported. Fix the oracle before implementation, never derive it from output."
)

ACCEPTANCE_METHOD = [
    "Independently run the assembled frozen Candidate using its declared entrypoint. Inspect actual "
    "outcomes afresh, even when all Task checks passed. Record observations in the independent_checks "
    "section of product_acceptance_report. Remove secrets, credentials and user data.",
    "Use agent-browser for the declared user origin, interact and inspect the final visible DOM before "
    "any reload. Capture the visited URL, user action and resulting visible text. A native UI, helper "
    "test, local substitute, HTTP health response or early success indicator cannot prove the journey.",
    "Exercise two independent principals or processes. Record their distinct logical resource IDs, "
    "successful owner access, a denied cross-access probe, and resource counts before, while live and "
    "after normal idle cleanup. Never invoke a test-only reclaimer.",
    "Measure the specified metric in milliseconds on repeated real requests. Keep raw samples including "
    "slow responses. Trace one interaction through every declared module in order, retaining a common "
    "trace ID and the observed result at each boundary. Include actual redacted observations.",
    "For each frozen boundary_cases input, independently exercise the Candidate and record the observed "
    "string in boundary_results as {case_id, actual}. In completed_actions end one redacted "
    "command line per case with [case_id] <actual>, e.g. probe [empty] zero rows. Compare against the Plan, never copy expected. "
    "If a comparison fails report a product gap, and if evidence is unavailable report blocked.",
    "Publish a Reader work-record before submitting. Use the authorized artifact recover command. "
    "Set report_draft to the exact compact JSON string of independent_checks, completed_actions to the "
    "commands and redacted tool results, pending to [], next_step to submission and evidence_files to []. "
    "Cite the returned work_record_ref in evidence_refs of the checked journey and each of its assertions.",
    "Report unavailable tools or dependencies as blocked. For product failures send bounded gap tasks "
    "with evidence, reproduction steps and affected modules. Never fill a passing report with guesses.",
]
