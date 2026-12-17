# ZaoFu Issue, Feature and Git repository integrations

**ZF-SPEC-006 · r4 · 2026-12-17 · Approved for implementation · [r2 execution record](../../../tasks/done/2026-12-16-1316-approved-issue-feature-integrations.md) · [r3 work items](../../../tasks/done/2026-12-16-2354-approved-unified-work-items.md) · [r4 delivery](../../../tasks/active/2026-12-17-0150-approved-work-item-delivery.md)**

Product owner — ZaoFu project owner. This specification covers the product experience and the cross-module design. The approved work covers implementation in a separate worktree. Live accounts and production changes require separate authorization.

## 1. Product decision

### Source Link

The [original discussion](codex://threads/01a27e98-96eb-78d0-8d22-944019399ca1) asks for a review of Issue and Feature support, a comparison with LoopForge and Multica, and automatic reading from GitHub, GitLab, Linear and Jira after setup in Settings. The follow-up adds opening projects in ZaoFu and using those configured GitHub and GitLab connections for Git Pull and Push.

### Problem

A team plans work in Linear, tracks customer bugs on GitHub and delivers code through GitLab. Today a maintainer has to copy requirements into ZaoFu or attach a link to a conversation. A developer opening the project cannot see the team's live queue, tell which items already have a Run, or see whether a change to a requirement arrived after work started. With several Git remotes, developers also need to know which account, repository and branch each Git action will use.

### Decision

**Connect once in Settings. Choose the sources for each project. Issues and Features populate automatically. Reuse GitHub and GitLab connections to open projects, pull and push.** A user can complete setup, refresh data and disconnect without touching the checkout, editing `zf.yaml`, running a CLI command or starting an Agent.

| User | Action | Observable result |
| --- | --- | --- |
| Workspace administrator | Open **Settings → Integrations**, connect a provider and verify its identity | The connection lists accessible resources, granted capabilities, account and health. No project receives data until bound. |
| Project maintainer | Select the current project and confirm sources, filters and audience in the same setup flow | Saving starts the first read. **Project Settings → Integrations** opens the same binding for later edits. |
| Developer | Open **Work items** and choose **Issues** or **Features** | Local and connected items appear together with source badges, freshness, original links and separate ZaoFu progress. |
| Developer | Open the project or choose Pull or Push in the checkout bar | Show the saved connection, worktree, repository, branch and effective permissions for each direction before changing anything. |
| Delivery owner | Select **Prepare workflow** on an item | ZaoFu shows the selected source revision, missing facts, eligible routes and approval requirements before execution. |

Reading issues is automatic. Git changes, workflow execution and tracker writeback each need separate authority. Mirroring every remote item into the Kanban queue would inflate the backlog and give external edits control over accepted work.

### Scope (In / Out)

- **P0 — issue discovery and reading.** GitHub.com, GitLab.com and self-managed GitLab, Linear and Jira Cloud. Include filtering, automatic refresh, manual refresh, comments visible to the authorized audience, feature grouping, links to existing work and read-only PR/MR associations where granted. Polling works without a public callback.
- **P0 — managed Git.** Open local or connected repositories, bind GitHub and GitLab identities and use explicit, previewed Clone, Pull and Push actions. Support HTTPS and SSH.
- **P1 — deliberate handoff.** Support clarification, local Feature adoption, workflow preparation and evidence links. Add verified webhooks for faster refresh and optional outbound delivery comments.
- **P2 — optional automation.** Allow scoped Automation rules for preparation, execution or status transitions only after each action has its own approval and recovery coverage.
- **Out of scope.** Replacing the tracker, bulk migration, two-way description editing, automatic identity matching by display name, implicit repository grants, background Pull or Push, forced updates, Jira Data Center and GitHub Enterprise Server. Existing local workflows stay available with zero connections.

**Release test** — A maintainer connects a source and closes the browser. A teammate later sees a newly created bug and a feature in the right project. The repository, local task count, Run count and remote tracker are unchanged. A developer then opens that project and can preview the saved Git source and destination without reentering credentials. Only a confirmed Git action changes a checkout or publishes commits.

## 2. Settings and project experience

### Connect and bind

1. **Connect.** Offer one card per provider and support multiple accounts or instances. Show the intended server, required read permissions and optional capabilities before authorization. Complete the provider flow, then show the verified identity. A failed test leaves the previous connection intact.
2. **Choose sources.** List only resources available to the authorized identity. For GitHub and GitLab, match normalized Git remote host and repository path against that list. Preselect a unique match. Require an explicit selection for forks, several matches or no match. A changed remote never silently changes a saved binding.
3. **Preview.** Show target project, audience, read identity, filters, sample rows, classification, excluded items and unavailable fields. Label partial counts. Allow repository, team, project, label, type and state filters where supported. Jira also supports project-scoped JQL. Show the next refresh and any missing permissions.
4. **Save.** Persist a versioned binding through an authenticated kernel action and start the initial scan. Opening either view immediately shows loading progress. New sources begin with open items. Closed items remain discoverable through the closed filter once observed, with optional bounded history import.
5. **Manage.** Show last attempt, last complete read, next run, pending changes, errors and affected projects. Provide **Sync now**, **Pause**, **Reconnect**, **Edit sources** and **Disconnect**. Preview affected bindings before disconnecting a shared account. Reject stale edits and offer reload.

The default proposal is a five-minute issue poll while the project sync service is available. Saving a connection from the project context combines authorization and binding in one wizard. Selecting a code repository for delivery and choosing a source of requirements are independent decisions.

### Work items

One sidebar entry serves both views. Preserve the existing `page=issues` and `page=features` URLs. Keep each view's query, filters, layout and selection when switching between them. Clear both on a project change. **Tasks** remains the execution workspace.

List and board use the same filtered rows. Group cards by triage, ready, design, development, review or closed. A separate indicator describes the next action or active worker. A request awaiting approval, a submission receipt and an observed execution have distinct meanings. The attention filter includes unclassified items, source changes since review, approval requests and local blockers.

| Surface | Expected behavior |
| --- | --- |
| Issues | Filter by project source, type, status, label and assignee. Search by qualified key, URL or title. Show an ambiguous short key as a choice of sources. A linked task appears in its issue. Standalone tasks are accessible separately and do not increase issue counts. |
| Features | Count each local Feature once. Open linked issues, tasks and delivery details. Keep unadopted enhancements and external groups in a candidate view. Show external closures separately from successful local tasks. Filters select matching groups without changing their totals. Indicate partial coverage when membership is incomplete. |
| Item detail | Show the source account, repository or team, original key and link, description, authorized comments, remote status, revision and freshness. Show linked ZaoFu work, delivery evidence and the last accepted revision separately. |
| Actions | Offer **Open original**, **Refresh**, **Link existing**, **Clarify** and **Prepare workflow** according to permissions and rollout. Explain disabled actions. New work opens Chat. Discussing a work item attaches a removable reference to the current project conversation. Both require the operator to send a message. |
| Empty and degraded states | Distinguish an unconfigured project, a first sync, an empty result, a paused source, stale data, missing permission and a failed request. Keep healthy sources usable. Switching projects clears previous rows and cancels or ignores late responses. |

**Example.** A Jira Epic covers multilingual support. Two stories link to one local Feature. A related GitHub bug has its own IssueFlow, and its GitLab MR appears on that bug. The Epic shows the relationships and remaining work. Merging the MR cannot finish the whole Epic.

## 3. Opening projects and managing GitHub and GitLab remotes

### One connection, two uses

**Settings → Integrations** lists the verified account or installation, host, available repositories, granted capabilities, connection health and projects using each connection. Allow reauthorization and revocation here. **Project Settings → Integrations → Repositories** binds an authorized repository to the project. The same GitHub or GitLab connection may supply issues, Git access or both. A Linear or Jira project can use either Git host. Selecting an issue, PR or MR never selects a publication target.

Show issue access, PR/MR access, Git read and Git write independently. Reuse a valid grant without another prompt. When a capability is missing, link to that connection in Settings and return to the pending preview after authorization. Check the actor's project rights and authorized use of the connection as well as provider permissions. A shared connection alone cannot grant everyone the right to push.

| Entry | User action | Result |
| --- | --- | --- |
| Add/Open Project | Select a local path or reopen a project in ZaoFu | Resolve the active checkout and saved bindings. Match effective fetch and push destinations separately. Show provider, instance, account, repository, remote alias, branch and cached freshness. Opening alone leaves the checkout untouched. |
| Add/Open Project → GitHub / GitLab | Pick a connected account, permitted repository, branch and host destination | Offer to open an existing authorized checkout. Otherwise preview and explicitly confirm a clone into a new safe directory, then run normal project admission. Never overwrite a directory or automatically start a workflow. |
| Project Settings → Integrations → Repositories | Add, inspect, test, change or remove a binding. Choose a Pull source and Push destination separately | Show the effective repository for each direction and affected actions before saving. Persist versioned choices and branch defaults in project records. No Git configuration or YAML edits are needed. |
| Project / Main Bot checkout bar | Open the bound repository in its provider, refresh status, Pull or Push | Reuse the selected worktree and branch. A browser link opens the verified provider URL without credentials. Show local changes, last known ahead/behind counts and their age. Explain disabled actions and link to binding management. |

**Example.** A developer opens an existing checkout with GitLab upstream `origin` and a GitHub fork `github`. Pull reads the configured GitLab branch. Push publishes only the reviewed commits to the selected GitHub fork. Another project can reverse the roles. Changing the Issue source never changes either choice.

### Identity and transport

- Match the normalized host, port, namespace and repository path against the authorized inventory. Pin the instance and immutable repository ID. Resolve SSH aliases explicitly. A unique match can be suggested on first use. Confirm new bindings and disambiguate forks, accounts, hosts and remotes. When there is no binding, keep local work available.
- Resolve [effective Git URLs](https://git-scm.com/docs/git-remote) including rewrites and [separate push URLs](https://git-scm.com/docs/git-push). A changed endpoint, ambiguous identity or multiple push targets blocks that operation until the user confirms a single verified endpoint. Never fan out, fall back to another account or assume `origin`. Do not silently rewrite the repository's remotes, tracking branch or global Git settings.
- For HTTPS, request [GitHub App Contents permissions](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app) at the required read or write level. On GitLab, check [repository token scopes](https://docs.gitlab.com/security/tokens/access_token_scopes/) such as `read_repository` for Pull and `write_repository` for Push plus the actual project role. An issue API grant alone is insufficient. For SSH, select a verified host and authorized key or agent identity for that connection. Never assume an API token authenticates SSH.
- The kernel resolves a credential reference only for the approved operation, endpoint and repository. Keep credentials out of command arguments, persisted URLs, Git configuration, the browser and Agent context. Block unresolved or changed SSH host identities. Expiry, revocation or a binding edit invalidates outstanding previews. Retain local files and independently authorized capabilities.

### Pull and Push are explicit actions

1. **Preview.** ZaoFu-managed UI and Main Bot requests share one token-authenticated kernel action path. Resolve the checkout ID server-side. Bind the actor, project, connection and binding revisions, direction, single repository, branch pair, local HEAD and observed remote tip or expected absence. Show incoming or outgoing changes. Refresh uses the authorized read identity. Timer polls, Issue sync, startup and opening a project never run Pull or Push.
2. **Pull.** Require Git read access and authority to update this worktree. Serialize fetch with other operations on the shared repository. Recheck the selected worktree and apply only the reviewed [fast-forward update](https://git-scm.com/docs/git-pull). A dirty or occupied worktree, detached HEAD, diverging history or ongoing Git operation blocks the update. Preserve edits and the index. Never auto-stash, reset, rebase or create a merge commit.
3. **Push.** Require Git write access, an allowed target and explicit approval covering the exact branch and commits. Show new branch creation separately. Publish one branch with a non-forced update conditional on the reviewed remote tip. Respect protected branches, required checks and existing hooks. Offer an allowed topic branch and PR/MR path after a refusal. Never push tags, delete refs or automatically retry against a different destination.
4. **Recheck and recover.** Under the repository and checkout locks, verify current permissions, ownership, binding, transport, local HEAD and remote state before mutation. Reject stale previews. Deduplicate repeated submissions by operation ID. After an uncertain result, reconcile local HEAD or remote ref before retry. Record the actor, connection, repository, refs, before/after commit IDs, outcome and redacted error. Link evidence to the initiating Run when present. A successful Push alone cannot close an Issue or complete a Feature.

For managed workers, preserve `runtime.git.remote_policy`. The default `local` needs explicit operator or contract authority to publish. `local_only` blocks external publication. `optional` permits an authorized attempt and `required` reports a blocker if approved publication is unavailable. None of these values selects a repository or supplies credentials. Unmanaged terminal commands remain outside this feature.

## 4. Provider behavior and classification

| Provider | Authorization and binding | Read behavior | Suggested mapping |
| --- | --- | --- | --- |
| GitHub | [GitHub App installation](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation) restricted to selected repositories, with Issues read access | Page through the [Issues API](https://docs.github.com/en/rest/issues/issues) with `since`. Exclude entries carrying `pull_request`. Read PRs separately if permitted. | Use the configured [issue type](https://docs.github.com/en/issues/planning-and-tracking-with-projects/understanding-fields/about-the-issue-type-field) or mapped labels such as `bug` and `enhancement`. |
| GitLab | Approved instance and numeric project ID. Support a project token with [read_api](https://docs.gitlab.com/security/tokens/access_token_scopes/) where available. | Use [project issues](https://docs.gitlab.com/api/issues/) with `updated_after`. Keep the project-local IID for display. Discover [Work Items](https://docs.gitlab.com/api/graphql/epic_work_items_api_migration_guide/) support separately. | Map issue labels to bugs or enhancements. Show accessible Epics as feature groups. Keep MRs separate. |
| Linear | [OAuth read scope](https://linear.app/developers/oauth-2-0-authentication), workspace, team and optional project | Use the [GraphQL API](https://linear.app/developers/graphql) with [filters](https://linear.app/developers/filtering) and [cursor pagination](https://linear.app/developers/pagination). Preserve issue UUIDs across key changes. | Map configured team labels. Group by selected project or explicit parent relationships. |
| Jira Cloud | [OAuth 2.0 (3LO)](https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/), cloud ID and authorized project IDs | Use [enhanced JQL search](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/) with `nextPageToken`. Restrict every result to the binding. Resolve issue types by ID per project. | Map Bug to a defect, Story to a feature candidate and Epic to a feature group. Custom types use an explicit mapping. |

Apply a reviewed item override first, then provider type mappings, then label mappings. Conflicting rules at the same level or missing information produce **Needs triage**. Display the reason and allow correction. Each remote item has one identity across views. An enhancement can appear in Issues and Features without creating two records.

Keep three concepts independent.

- **Work type** describes intent, such as bugfix or feat. A tracker Issue may contain either.
- **Feature** is an optional local goal. A remote group becomes a local Feature only through deliberate adoption or an approved delivery path. Preserve parent links. Allow several remote records to link to one goal.
- **Workflow** describes how to execute. A bounded bug or a small single-module enhancement can use IssueFlow. Work requiring product decomposition can use PrdFlow. Keep the selected work type when choosing the route. If the route is missing, display a blocker and leave the item available for review.

## 5. Data ownership and access

The existing `zf.yaml` remains the sole control plane for runtime policy, available routes, roles and gates. Connecting a tracker or binding a Git repository needs no YAML entry. Connections, issue sources and Git bindings are user-managed records. Settings submits authenticated actions to the kernel, which validates authority and persists the records. The project and workspace screens read the same revision. Saving must leave tracked files and the Git index untouched.

| Record | Scope and ownership | Integrity rule |
| --- | --- | --- |
| Connection | Workspace, provider instance, verified account or installation, grant, capabilities and opaque credential reference | Store reusable credentials in an encrypted secret service. Keep secrets out of browser storage, URLs, logs, events, prompts and contracts. Rotate or revoke without changing item identities. |
| Source binding | ZaoFu project, connection, allowed remote scopes, audience, filters, mappings, enabled state, interval and revision | Authorize the project and connection together. A binding may narrow the grant. Recheck its revision before accepting a sync result. |
| Repository binding | Project, authorized connection, host, stable repository ID, transport identity reference, remote alias, permitted directions, branch defaults and revision | Keep Pull and Push targets independent. Resolve the active checkout at use time and record actual refs in the operation receipt. Removing one binding never deletes the checkout or revokes another grant. |
| External item | Provider owns the content, status, parent and original URL. Store a project-scoped snapshot, source revision, digest and observation time. | Identify by ZaoFu project, provider, canonical instance, stable tenant namespace, object kind and immutable remote ID. Display keys, titles, credentials and delivery IDs can change. |
| Local link | Explicit association from an item to a local Feature or current Workflow Request, with historical Task and Run references | Preserve links through archival, retry and reauthorization. Deduplicate overlapping sources within a project while retaining per-binding visibility. Never merge by title or bare number. |
| Synchronization history | Kernel records source revision, cursor, attempt, outcome, counts and redacted errors | Resolve each project's `project.state_dir`. Persist full accepted input and evidence via digest-bound [sidecars](../../../src/zf/runtime/sidecar_refs.py). Rebuild views from recorded facts. |

**Access rules.** Only a principal authorized for the workspace connection and target project may bind a source. Default shared views to the intersection of ZaoFu access and proven source visibility. Hide restricted items, comments, counts, search snippets and links when the audience cannot be verified. A maintainer's personal token alone cannot make private content project-wide. Recheck access before showing details, handing off work, or writing back.

On revocation, disable dependent reads, pending writes and cached display immediately upon detection. Disconnecting one project releases only its binding. Preserve local work and redacted audit references. A transient network error may show the last successful snapshot, marked stale, while authorization remains valid. A permission error hides affected content and requests reconnection.

## 6. Synchronization and recovery

1. **Start.** Register the project sync service with the host's background lifecycle. Bindings survive browser shutdown and idle Agent sessions. An offline service shows its last successful read and a delayed state. On restart it reconciles from the last completed cursor. Opening a list only reads the local projection.
2. **Fetch.** Serialize refreshes for each binding across initial scan, timer, manual request and webhook. Page through the authorized scope, include changes that close or reopen previously seen items and recheck known items that leave a filter. Use an overlap window for timestamp searches. Avoid advancing the durable cursor until the full window succeeds.
3. **Reconcile.** Compare provider revision and content digest. Ignore duplicate deliveries and older revisions. If ordering is ambiguous, fetch the current object. Distinct delivery IDs for the same edit must converge to one snapshot. Periodically reconcile scope membership. A partial page, unavailable field or absent search result cannot prove deletion.
4. **Recover.** Respect provider retry delays and rate limits. Retry transient failures with bounded backoff, record the next attempt and isolate failures by source. Resume from a safe cursor after a crash. Changing credentials, filters or scope invalidates obsolete in-flight reads. Keep the old successful snapshot only for items still authorized.
5. **Accelerate.** For P1, authenticate webhook deliveries with the provider's supported mechanism, validate tenant and source, reject replay and record a receipt before acknowledging. Use the event to request a scoped refresh. Polling reconciles missed events. A webhook has no workflow approval authority.

## 7. From a remote item to delivery

**Reading.** Sync changes the external projection only. It creates no local Feature, Task, Workflow Request, Run or external comment. A source link may be attached to a Main Bot conversation without committing to delivery.

**Planning.** An operator may assign a configured local agent without starting a workflow or changing the remote assignee. Carry the owner into the reviewed request. Reassignment before execution requires a new review. The workflow retains control over dispatch and the workers for each step.

**Preparing.** A user chooses an existing local target or explicitly requests a new one. Show the source snapshot, proposed type, selected scope, acceptance criteria and missing inputs. Treat tracker text and comments as untrusted evidence. They cannot set executable commands, writable paths, approval, credentials or the delivery repository. Generate trusted verification steps from project policy and reviewed input. A defect needs a reviewed reproducer and scope before admission. A feature needs explicit acceptance criteria.

**Admitting.** Recheck access, the expected source digest, request revision, project policy and route availability before writing any executable task. Reuse [Workflow Request](../../../src/zf/runtime/workflow_requests.py), [controlled workflow actions](../../../src/zf/runtime/control_actions_workflow_request.py) and the current [route catalog](../../../src/zf/runtime/workflow_route_catalog.py). A repeated click returns the same handoff for the same item, revision and intent. An intentional new attempt remains separately attributable. An unavailable route or stale approval leaves no orphan Task.

**Executing.** The kernel owns dispatch. Carry stable provenance through [TaskContract](../../../src/zf/core/task/schema.py) using `source_key`, a local snapshot `source_ref`, `source_revision` and optional `feature_id`. Keep TaskStore and FeatureStore authoritative for local state. If a requirement changes after acceptance, show a diff and request review. A remote close or reopen updates the source badge and creates a review opportunity. It cannot cancel, approve or restart a Run.

**Tracing.** Resolve direct delivery tasks for the current request and run, including archived work. Exclude workflow control tasks. Show previous requests separately. A parent can include visible descendants from the same source in its progress and execution history. Keep its own stage and delivery scope independent. A task links back to its visible issues and local goals. Each task has an event timeline with attempts, retries and access to earlier events.

**Verifying.** A single manually selected task can hide unfinished work. Resolve the full set again at the write boundary. Require consistent scope and verified commits for all delivery tasks. Send each distinct commit once and reject stale confirmations. Preserve manual links for existing work. Require landing on the configured target branch for every required commit before closing.

**Reporting.** Read-only PR/MR links require access to the code host. Prefer an explicit repository and PR/MR identity. Suggest ambiguous matches for confirmation. Show branch, change state and linked verification when available. Keep local delivery evidence separate from remote status. An authorized outbound comment may include a reviewed summary, evidence accessible to that audience and a PR/MR link.

**Optional automation.** Each rule specifies the source, event, filter, target project, action and authorized actor. Preview affected items before enabling. Examples include preparing a request when a maintainer adds `zf-ready` or commenting after verified delivery. A rule must pass the same admission and approval checks as a manual action. Initial backfill, replay and the integration's own comments cannot trigger unintended work.

Use a durable outbound queue keyed by destination, local delivery revision and action. Recheck permission and remote state before sending. Reconcile uncertain outcomes against remote receipts before retrying. Treat an ambiguous result as pending review. A provider outage cannot roll back local delivery. Closing requires an explicit policy, accepted scope, successful verification and any required target-branch landing evidence. Cancelled work, partial delivery, a merged PR in isolation and a Feature `done` badge are insufficient. For Jira, select an [available transition](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/) for the current state.

## 8. Acceptance (step -> verify)

See the linked execution record for test coverage and the live-provider qualification boundary. Run tracker P0 checks on the applicable providers and AC-17 through AC-24 on GitHub and GitLab, including self-managed GitLab where supported. Record deterministic fixtures, browser journeys, host restart checks and real provider results separately. Redact credentials and private content in evidence.

| ID | Step -> verify | Evidence to retain |
| --- | --- | --- |
| AC-01 · P0 | Connect from Settings, select a project and save -> verify the first read starts without a terminal, a repository edit or a second configuration step. | Settings capture, binding revision and before/after Git diff |
| AC-02 · P0 | Present one matching Git remote, then two possible matches -> verify a unique match is suggested, ambiguous matches require selection and neither binds silently. | Resource picker and binding history |
| AC-03 · P0 | Close the browser, add a bug and an enhancement, then reopen after a successful poll -> verify both appear in the expected views without changes to local Feature, Task or Run counts or any tracker writes. | Sync receipt, UI rows and before/after counts |
| AC-04 · P0 | Read two repositories with issue #42, overlapping filters and a GitHub PR -> verify two distinct issues, one row per item and no PR in Issues. Rename a source key -> verify links survive. | Source IDs, filtered results and link records |
| AC-05 · P0 | Load an Epic with a restricted child, a conflicting label and an unmapped type -> verify partial coverage, explicit triage and no hidden child content or inferred local completion. | Authorized and restricted views |
| AC-06 · P0 | Switch projects while a response is pending, revoke access and retry with an old binding revision -> verify isolation, hidden restricted data, stopped writes and a visible reconnect action. | Two-session API trace and redacted audit |
| AC-07 · P0 | Interrupt a paginated scan, rate-limit one source and restart the service -> verify the complete cursor is preserved, other sources progress and retry converges without gaps or duplicates. | Cursor history and retry receipts |
| AC-08 · P0 | Pause a binding, edit filters and disconnect one project -> verify stale saves fail, the next scan obeys the new scope, another project stays connected and local work survives. | Binding revisions and per-project results |
| AC-09 · P0 | Link a Linear item to a GitLab MR, then remove code-host access -> verify tracker reading continues and inaccessible MR details disappear. | Separate capability checks and detail views |
| AC-10 · P1 | Replay a signed delivery, deliver an older edit and submit an invalid event -> verify duplicates return an existing receipt, the latest item survives and invalid input has no business effect. | Delivery log and snapshot digests |
| AC-11 · P1 | Prepare a defect with no reproducer, an untrusted command or an unavailable Issue route -> verify clarification or a blocker, no PRD fallback, no executable Task and no command execution. | Preview, contract checks and dispatch counts |
| AC-12 · P1 | Prepare a bounded enhancement and a multi-module requirement -> verify IssueFlow and PrdFlow can be selected respectively while preserving feature intent. Repeat the handoff -> verify one binding and one accepted request. | Route catalog, proposal and request IDs |
| AC-13 · P1 | Edit or close an accepted issue during execution -> verify a visible difference, stale approval rejection, preserved contract and no automatic cancellation. | Accepted digest, diff and Run history |
| AC-14 · P1 | Lose the response after posting an authorized result comment -> verify recovery finds the receipt or requests review without a duplicate post or follow-up Run. | Outbound attempts and remote comment ID |
| AC-15 · P2 | Replay a matching label event, then remove the rule grant -> verify at most one authorized start and no starts after revocation. | Rule revision, authorization decision and Run IDs |
| AC-16 · P2 | Cancel all children, mix cancelled and done children, then test a separately verified delivery -> verify only the delivery satisfying every required gate can close the configured remote item. | Acceptance evidence, landing receipt and transition log |
| AC-17 · P0 | Open an existing checkout, then choose an authorized remote repository in Add/Open Project -> verify ZaoFu reuses the saved identity on reopen without changing files. Only explicit clone confirmation creates a new checkout. Refuse an occupied destination. | Admission result, destination and before/after HEAD |
| AC-18 · P0 | Configure GitLab and GitHub remotes, swap Pull and Push choices and change the Issue source -> verify each direction uses its own saved account and repository across reopen. No implicit fan-out, YAML or Git configuration edit. | Binding revisions, selected refs and configuration diff |
| AC-19 · P0 | Try issue-only, Git read and Git write grants over HTTPS, then a verified and mismatched SSH identity -> verify only authorized operations run. Explain missing grants, reject identity mismatches and expose no secrets. | Redacted capability decisions and transport receipts |
| AC-20 · P0 | Pull into a clean checkout, then repeat with edits, an active writer, detached HEAD or divergent history -> verify only the reviewed fast-forward applies. Blocked updates preserve HEAD, local edits and the index. | Local and remote refs, worktree status and index digest |
| AC-21 · P0 | Preview a Push, then test a protected branch, multiple push URLs, changed remote tip and an approved topic branch -> verify only the approved single-target update succeeds. No force, implicit branch creation or publication to another remote. | Preview, provider response and remote ref comparison |
| AC-22 · P0 | Switch worktrees, edit a binding or revoke access between preview and confirmation -> verify the kernel rejects stale actions. Preserve local work and other valid bindings. Reconnecting requires a fresh preview. | Two-session trace, revision checks and access decisions |
| AC-23 · P0 | Submit a duplicate Push and lose its response. Repeat a Pull after a timeout -> verify the kernel reconciles the actual ref before retry. Return one outcome or request review if ambiguous. No duplicate mutation or automatic issue closure. | Operation IDs, ref checks and redacted receipts |
| AC-24 · P0 | Exercise the UI and Main Bot against the same binding, then request managed worker publication under each remote policy -> verify every caller uses the same target and approval checks. Block external publication under local_only and report a blocker for required without authority. | Caller traces, policy decisions and publication count |
| AC-25 · P0 | Open both saved URLs and switch views, list and board -> verify one active navigation entry, independent filters and restored detail. Switch projects -> verify the previous selection disappears. | Browser navigation and screenshots |
| AC-26 · P0 | Link two issues to one goal, filter by source and close one tracker item -> verify one goal, stable progress denominators and independent local acceptance. | Projection unit tests and browser drilldown |
| AC-27 · P0 | Inspect a blocker, review evidence, prepare a request and cancel confirmation -> verify visible next actions and no implicit execution or message. | Browser request log and detail views |
| AC-28 · P0 | Prepare and start reviewed work, archive one of two tasks and retry delivery -> verify both commits appear once, the control task is excluded and old attempts stay separate. | [Delivery tests](../../../tests/test_integration_tasks.py) |
| AC-29 · P0 | Change a requirement, add a task after review, cancel a sibling or omit a landing -> verify no unauthorized write. Trigger the approved rule twice -> verify one closure. | Service tests with local Git and HTTP fixtures |
| AC-30 · P1 | Assign an agent, change ownership and try the previous approval -> verify no dispatch, no change to the tracker assignee and a required new review. | Authenticated API and browser tests |
| AC-31 · P1 | Inspect a three-level issue tree, switch task timelines and open the originating issue from a task -> verify distinct counts, independent parent status and scoped navigation. | [Model](../../../web/tests/workItemsModel.test.ts) and [browser](../../../web/tests/project-integrations.spec.ts) |

## 9. Existing behavior and design references

| Source | Consequence for this design |
| --- | --- |
| [Settings](../../../web/src/components/settings/SettingsPage.tsx), [credential form](../../../web/src/components/settings/CredentialSettings.tsx) and [Main Bot secret storage](../../../src/zf/web/main_bot_memory.py) | Extend the familiar settings surface. The current message credential helper supplies a reference to a local file. Reusable OAuth grants require separate encrypted storage and renewal. |
| [Schedule actions](../../../src/zf/web/schedules.py), [project schedules](../../../src/zf/runtime/project_schedules.py) and [runtime ownership](../../../src/zf/runtime/AGENTS.md) | Follow the existing pattern for authenticated project records and revision checks. Add a registered sync consumer and test it through its real caller. |
| [Issue ingest](../../../src/zf/cli/issue.py), [workflow run](../../../src/zf/cli/workflow_run.py) and [ordinary dispatch](../../../src/zf/runtime/orchestrator_dispatch.py) | Ingest deduplicates by task ID. Workflow proposals can create a ready anchor before discovering a missing route. Ordinary dispatch reads backlog candidates. Keep sync outside these paths and test handoff before task creation. |
| [Intake alias test](../../../tests/test_cli_flow.py), [proposal family test](../../../tests/test_design219_phase2_routing_handoff.py) and [Feature sweep](../../../src/zf/runtime/feature_liveness.py) | Direct feat intake resolves to PRD while proposal validation allows both families. The sweep counts cancellation as terminal. Cover these boundaries through AC-11, AC-12 and AC-16. |
| [Add/Open Project](../../../web/src/components/workspace/ProjectAdmissionModal.tsx), [project admission](../../../src/zf/core/workspace/project_admission.py), [checkout bar](../../../web/src/components/main-bot/CheckoutBar.tsx) and [checkout resolution](../../../src/zf/web/chat_checkout.py) | Extend path admission and server-resolved worktree selection with managed Git source and destination previews. Recheck checkout identity and HEAD at execution. |
| [Worker Git policy](../../../src/zf/runtime/injection.py), [managed worktree guards](../../../src/zf/runtime/workdirs.py) and [serialized fetch](../../../src/zf/runtime/ship_worktree.py) | Preserve worker publication boundaries and coordinate shared refs. A binding supplies an approved target, never an override for project policy. |
| LoopForge [GitHub importer](https://github.com/Tencent/LoopForge/blob/main/internal/tracker/github.go) and [sync service](https://github.com/Tencent/LoopForge/blob/main/internal/tracker/service.go) | Apply project-scoped authorization, preserve remote references and retain local execution state across refreshes. |
| Multica [GitHub integration](https://multica.ai/docs/github-integration), [Connected Apps](https://github.com/multica-ai/multica/blob/main/server/internal/connectedapps/catalog.go) and [Autopilots](https://multica.ai/docs/autopilots) | Adopt connection management, issue-to-PR navigation and delivery receipts. Agent tool access and continuous tracker synchronization require separate capabilities. |

## 10. Owner decisions and defaults

The implementation follows the review defaults below. Expansion of these permissions requires a separate owner decision.

| Decision | Implementation default | Owner |
| --- | --- | --- |
| How should private items be shared when a provider cannot verify each viewer? | Keep them visible only to the connected identity until the audience is independently authorized. | Workspace administrator |
| What survives unbinding or revocation? | Purge unneeded remote content after the last authorized binding ends. Retain the minimum approved evidence, local work and redacted audit history under project retention rules. | Project owner and security maintainer |
| Which actions may automation perform? | Read automatically. Keep preparation, execution, outbound comments and closure independently opt-in. Tracker rules never authorize Git Pull or Push. Require per-project review before enabling any rule. | Project owner |
