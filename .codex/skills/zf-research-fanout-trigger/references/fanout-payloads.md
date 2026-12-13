# Research Fanout Trigger Templates & Sequence

## Fixed Role Template (`research-fanout.fixed.v1`)

```yaml
template_id: research-fanout.fixed.v1
pattern_id: research-fanout
roles: [source_researcher, product_analyst, technical_analyst, risk_critic, synthesizer]
outputs: [research_summary, evidence_refs, open_questions, prd_prompt_input, refactor_prompt_input]
```

First four run as `fanout.children`; `synthesizer` runs as `aggregate.synth_role`.

## Task & Workflow Proposal Commands

```bash
zf workflow routes --task TASK-ID --format json
zf workflow start \
  --task TASK-ID \
  --route research:fixed \
  --objective "<research topic>" \
  --parameters-json '{"topic":"<research topic>","request_id":"REQ-ID","request_revision":1,"expected_output":"research synthesis plus PRD/refactor prompt inputs"}' \
  --propose \
  --format json
```

Sequence: `Workflow Request revision -> research Task -> zf workflow routes -> zf workflow start --propose -> operator approval -> zf workflow start --apply -> child reports -> aggregate synth -> workflow.result.available -> explicit research-adopt`.
