# Work record body and attachments

A work record (WRC) is an optional, nonterminal progress update. It cannot
complete a Task, establish independent acceptance, or authorize execution.
Use the notes or result scratch already authorized in the current briefing
by default. Cite qualifying events or refs directly under the existing
result contract. Delivery does not require an extra WRC publication.

## Prepare the body and attachments separately

1. Check the current briefing for the operation, attempt, pinned workdir, and
   existing write scope. Both the `--file` body and its attachments must be
   regular files already authorized in that workdir. Read access alone does
   not authorize publication from a project-root OUT directory, external
   scratch space, or a provider transcript. If there is no suitable writable
   location, pass the same JSON via `--stdin`, which is mutually exclusive
   with `--file`. Alternatively, cite evidence in existing authorized result
   fields or report the specific missing permission. Do not create a new
   product evidence directory, change guards, or use symlinks or copies to
   expand permissions.
2. `--file` points to the WRC **body**. Its root object requires all four
   fields below. The optional `report_draft` holds up to 8192 characters of
   an unfinished report within the overall 16 KiB limit. Native
   CommandExecution records, test logs, and result reports are **attachments**.
   Never publish them directly as the body or put a WRC body in result
   scratch that requires another schema.
3. Resolve `evidence_files` paths relative to the pinned workdir, regardless
   of the body file's directory. List only existing attachments with prior
   write authorization. Exclude absolute paths, `..`, and embedded credentials.

This example illustrates the format only. `tests.log` must already exist
in the current workdir and be authorized for retention as evidence.

```json
{
  "completed_actions": ["Ran and recorded this round of checks. Item-by-item acceptance is still pending."],
  "pending": ["Review the remaining acceptance criteria"],
  "next_step": "Add verified evidence references to the currently authorized result",
  "evidence_files": ["tests.log"]
}
```

Each of the three lists holds at most 16 nonempty strings of up to 1024
characters each. `next_step` is a nonempty string of up to 2048 characters.
The body is limited to 16 KiB, each attachment to 64 KiB, and the request ID
to 128 characters. Never present truncated evidence as complete. Prefer
existing durable refs or save explicitly scoped attachments under the
original evidence contract. Preserve provenance, identity, target version,
command, and exit code.

```text
zf artifact work-record publish --operation <current-operation> --file <authorized-body-path> --request-id <unique-record-id> --state-dir <configured-state-dir>
zf artifact work-record show --operation <current-operation> --state-dir <configured-state-dir>
```

For a Reader sharing a candidate, prefer `--stdin`. Keep `evidence_files`
empty and reference existing authorized evidence in the body. Publication
checks the current call, transport attempt and lease, fanout, and input
bindings. It requires no exclusive ownership of the anchor Task and leaves
the formal result draft intact. Start recovery with the briefing's recover
entry point.

If the per-publication attachment limit is exceeded, split the evidence
by acceptance criterion or command. Use a distinct request ID for each
batch and retain all events and sidecar refs. Store oversized or binary
originals through an artifact entry point allowed by the original contract.
Never delete evidence, change the original bytes, or substitute a summary
for the original. If no entry point is available, report the specific
limit and request controlled handling.

Use the current role's controlled submission credential without printing
it in the command or body. On failure, inspect the path or field named in
the error and correct the same record. A CLI rejection establishes neither
product failure nor successful publication or completion. After publication,
reuse a request ID only with identical body, attachments, and bindings.
Use a new ID for new progress. The returned WRC ref records progress that
has yet to be independently verified. Formal result validation and submission
remain required. When reading with `show`, continue paging with the returned
digest and `next_page_start`. Select an attachment with `--evidence <index>`.

## Locate native command evidence

Query the bounded hook index for the current actor and dispatch first.
Read the selected events and `raw_output` and verify the digest. Short
output may be inline, and the hook's `task_id` may be empty. An initial
asynchronous miss covers only the current window. Keep process and item
identifiers and refresh the bounded index when progress occurs. Avoid
repeated full scans and rerunning successful checks.

If needed, read the currently bound provider completed item within the
authorized scope. Verify the command, cwd, target commit, process or item
identity, exit code, and complete output. An ordinal identifies an item
independently of text line numbers. An event timestamp alone cannot prove
collection latency. Keep the exit code unknown when a log excerpt omits it.

When directing others to evidence, identify whether it is a native
attachment, an existing usable ref, or a WRC body. Explain the authorized
way to use it so the recipient need not infer the required packaging from
an external path alone. The current result contract and normal admission
checks still govern existing refs. Never fabricate a passing event.
