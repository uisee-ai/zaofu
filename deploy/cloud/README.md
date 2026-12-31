# Managed project execution

Use the cloud Dockerfile for the workspace and both sandbox containers. The Controller chooses the image by digest and sets ZF_PROJECT_SANDBOX=zfc.sandbox.v1 on explicitly approved workspaces only. The built-in Codex and Claude Code bridges share project_shell. Local execution and managed Ask keep their existing paths.

The runner has an offline project copy, a read-only image, and a private temporary dependency cache for one scope. No workspace volume, model keys, service account, or TLS keys are mounted there. Use relative paths. Git administration, hidden files, runtime state, credential filenames, links, nested repositories, and dependency directories are outside the supported file contract. Limits are 2,048 entries, 4 MiB per file, 16 MiB total, and 120 seconds per command. File content only is synchronized. Empty directories and chmod changes are not propagated. A failed command or read-only session never publishes changes.

On an interrupted multi-file commit, a remaining .zf-sandbox-recovery directory blocks further snapshots. Stop editing, preserve the checkout and journal, and have the workspace owner reconcile paths.json with the numbered original files and current contents. Remove the journal only after independently verifying the result. Concurrent editors should save before running commands. This is a recoverable file journal, not an atomic filesystem transaction.

## Main Agent tools

With Full Access selected, read a skill's main document first. Use `read_skill` with
`name` and one `path` or a `paths` array of up to 12 distinct linked Markdown references.
Single reads still return JSON text with `name`, `path` and `content`. A batch returns
`items` in request order. Inspect each item's zero-based `index` and `ok` before using
`content`. A partial batch reports failure and retains its successful documents.
All reads share the existing turn budget, project scope and file checks.

The Codex adapter reports verified dynamic tool outcomes, command exit codes and
batch counts without copying document text, command arguments or stderr into
diagnostics. A retry must start after a failed attempt in the same turn and use
the same tool and arguments. Unmatched failures remain visible.

## Chat permission choices

A writable, verified Gateway session can save a preference directly from the permission
selector. Preferences are scoped to the issuer, subject, workspace, project, conversation,
thread and checkout. A new chat defaults to Ask. An earlier turn, browser storage or a
fork cannot grant Full Access. Local and older workspaces keep Full Access in memory only.

Deploy Controller support for the machine-only project sandbox eligibility check first.
The workspace checks the current deployment, generation, project and policy when selecting
or restoring Full Access and before a new message or queued request. The browser checks
again on focus and every minute while Full Access is visible. A failed check falls back to
Ask and keeps the draft. A confirmed revocation also resets the saved choice. Concurrent
edits require the matching revision. A preference never replaces per-command admission or
grants access to extra directories. Changing it never replays a message.
