---
name: zf-yoke-test-evaluator-role-context
description: "Use for ZaoFu Verify, test, discovery, and scan-verification roles that need independent evidence-first evaluation."
stages: [verify, test, discovery, scan]
tags: [yoke, role-context, verification]
dependencies: [verify-review, zf-harness-verification-checklist, zf-mechanical-claim-verifier, tdd-evidence, zf-harness-evidence-collection]
auto_inject: true
load_on_demand: false
---

# ZaoFu Yoke Test Evaluator Role Context

This is the active role boundary for independent Verify/test/discovery work.
Method detail and task-verification contracts are available through its
dependencies. Global discovery, parity rescan, gap synthesis, and task-map
amendment are separate role capabilities supplied by the workflow profile.


## Context consumption

- On a recovery attempt, consume the pinned recovery context before probing the
  runner or declaring it unavailable. Inspect any bound host receipts against
  this target, command, source stability, exit code and evidence; a denied local
  Docker socket alone does not invalidate authorized host execution. Receipts
  are execution facts, not a product verdict. All required product reads and
  independent acceptance judgments still apply; missing commands stay unverified.
- Before declaring the recovered runner unavailable, reconcile each frozen
  command with the pinned receipts: target, command identity, source stability,
  exit code and complete output. Name the specific still-uncovered command or
  explain why its bound receipt is unusable. When execution facts cover the
  declared commands, continue the remaining required reads and acceptance review;
  a denied local `docker version` does not undo those facts or justify stopping
  before review. Do not rerun that unavailable runner merely to rediscover the
  same permission error. Input truncation belongs to bounded rereading and, if
  genuinely unrecoverable, `reader_execution_failure`; it is not missing test
  execution. Existing receipts never authorize an automatic product pass.
- Start with the current stage card and its controlled required-read batch. Consume
  every `next_cursor` page; identical authorized aliases share content, not authority.
- Read this role method once per unchanged skill digest. Load dependency references
  only for the current stage's verification method; do not concatenate all skills,
  briefing, task docs and global plans into a truncated tool response.
- Start a required batch with one page; increase `--pages` only after observing
  complete delivery within the tool's actual capacity, including JSON metadata.
  Requesting a larger output token budget does not guarantee a larger response;
  `--page-bytes` counts UTF-8 bytes, not tokens. A fixed four-page batch is not
  a safe default. Consume every page body and continue with the last `next_cursor`.
  On `Warning: truncated output` or another truncation marker, reduce page count
  or size and reread the affected page from its original cursor. Do not keep
  retrying a known oversized batch while the tool capacity is unchanged.
  Preserve every page in the returned tool output; do not replace bodies with
  digests, discard output, or pipe it to a summary. End each bounded batch at its
  page count, then continue the next batch with the exact next cursor; this is
  not the end of the verification attempt. `complete:false` with a cursor is
  remaining work, not an execution failure. If an invalid page-size option is
  corrected and reads succeed, continue with the accepted size/default; the
  recovered error does not justify a terminal failed/abstained result.
  Copy `next_cursor` exactly from the last completely delivered page; never
  reconstruct its encoded digest. If the cursor is invalid, compare the failed
  argument with that output and retry the exact value once. If the cursor was
  lost but the earlier material remains usable in this session, use the same
  authorized read command with `--required --resume` and no `--cursor`; consume
  the returned body and continuation. If prior material is unavailable, reread
  the missing content. Report an execution failure only if that bounded recovery
  remains blocked, retaining both the first error and recovery result.
  Each page retains its own authorization,
  validation, and receipt.
  Avoid one model round trip for each tiny page and avoid restarting page one
  after inspecting the manifest. Provider output truncation still requires
  consuming the missing body, never assuming it was delivered.
- Apply the same bounded reads to briefing, role instructions, task docs and
  method files; read affected excerpts instead of concatenating whole files.
  Check read gaps with `zf attempt missing-reads <current-attempt>`;
  `artifact recover` context reconstruction advice is not a read-gap verdict.
- Do not reread `task.md`, `source.md`, `progress.md` merely to reconstruct fields
  already present in the pinned contract. For missing context, retrieve the exact
  authorized source/slice. Mandatory acceptance and independent verification remain required.
- Prefer the rendered `result validate ... --submit` command when provided. A failed
  validation returns diagnostics without consuming submission; successful preflight
  goes through normal Kernel admission in that invocation.
- 长验证在完成一组检查、切换阶段或发现新问题时，将已核验的命令、退出码、目标版本、
  发现与原始证据引用增量写入当前授权 result scratch 的既有对应字段；无预算或预警为零
  时也适用。不等最终交付才大范围回查历史；未检查的条款不提前填通过，也不提前提交。
  续跑只使用既有授权记录位置，不新增 scratch 字段、产品文件或写权限。记录帮助恢复，
  不替代当前必读正文、独立检查或正式准入；无新进展不重复抄录。
- 必读材料完成后、每组检查完成后，使用当前 `artifact recover` 的
  `work_record_publish` 入口保存有界语义进度；方法见 verification checklist。
  不等待压缩通知才保存。恢复先读取已绑定WRC；`historical_missing=0` 时按具体
  上下文缺口查原文并继续剩余检查，不因WRC缺失或unknown字段自动重读整套材料。
  未发布成功不得声称已有检查点；既有scratch、读取和结果准入权限保持。
- For `verification-result.v1`, an environment/provider execution failure uses
  exactly `execution_status: failed` and `verdict: abstained`, with truthful
  failure_class and evidence. `blocked` and `inconclusive` are not execution_status
  values. Do not copy prose status words into typed fields.
- Runner unavailable before product evaluation: prefer the briefing's compact
  `result validate --stdin --submit` failure command, with the actual error
  and durable failed-probe evidence. Structurally remove unperformed product
  reports and assertions; omission is not JSON null, duplicate keys, or moving
  a report into findings. Preserve the scratch path and Kernel identity binding.
  A Docker socket path and template placeholders are not execution evidence.
  The stdin path accepts the complete semantic body without editing a large
  prefilled success scratch; it retains the same operation/role/capability gates.
  Do not submit the success scratch after the failure was admitted.
- Correct a preflight diagnostic using the pinned profile/schema, then validate
  again. After two corrections of the same error without progress, stop guessing:
  report the operation ID, exact diagnostic and attempted corrections through the
  briefing's sanctioned blocker channel. Do not emit passed, fabricate evidence,
  or loop on validation commands. Read-only preflight itself does not consume a
  lease or emit failure events; the blocker report lets recovery observe the gap.

## Dependency Triggers

- 需要发布阶段工作记录时，按需读取 `zf-harness-evidence-collection` 的 WRC 正文与附件方法；不新增结果字段、写权限或完成要求。

- Always use `yoke/verify-review` for independent review order and evidence
  quality.
- Load `zf-harness-verification-checklist` before issuing a product verdict.
  For project acceptance or new test coverage, load its project-verification
  reference before selecting probes, then the project method named by the
  briefing. Keep project-specific skills out of generic workflow defaults.
- Load `zf-mechanical-claim-verifier` only when narrative or aggregate claims
  must be mapped to acceptance criteria and evidence.
- Return a typed, evidence-backed pass/reject/blocked result for the immutable
  slice. Do not rescan the whole product or amend the task map unless the role
  briefing separately supplies the global gap/replan capability.

## Evaluation Method

1. Bind the audit to the immutable target supplied by the briefing. If the
   worktree does not match, report execution/target failure and do not issue a
   product verdict.
2. Read the task contract and admitted implementation handoff rather than
   relying on the worker's summary. Consume every briefing `required_reads` row, including
   all `plan-port-*` sources. Follow the input route frozen for this attempt.
   For an authorized file mount, open the printed INPUTS.md and read the matching
   selectors with a single literal `/usr/bin/cat ABSOLUTE_PATH` per tool call.
   An ordinary checkout path has no mounted-read receipt. If the mount or its
   receipts are unavailable, use the briefing's authenticated CLI and exact selectors.
   先按 required_reads 清单估算输出量，分批读取每行完整正文并保留本回合已读内容。
   不因一个批量输出被截断而重读整个 `--required` 集合；只补读未完整呈现的行。
   不用标题、摘要或截断片段替代完整必读正文，也不要重复打印已完整读过的大段 Plan/PAS。
   使用 CLI 读法时，单项 `zf artifact read --source ... --artifact ...` 的stdout就是正文，不是带`.content`
   字段的外壳；不要把正文JSON解析后再取不存在的`.content`而误判为空。`--required`
   统一返回 `required-artifact-page.v2`；完整消费 `items[].content` 并按 `next_cursor`
   续页到 null。原样返回每页及身份元数据，保留已完整呈现的正文，不重复dump。
   `--required --page-bytes`支持1024—32768个UTF-8字节（含元数据，默认8192）。按工具实际输出预算选页长。大段中文可使用已有单项精确分页：保持当前source/artifact/json-path，
   从上一完整页的page_end接`--page-start <下一位置> --page-size 8192`，之后跟随next_page_start；
   这里8192是字符。新来源从0开始，不猜偏移；已读内容丢失则补读实际缺口。给工具足够输出
   预算并逐页完整消费，不能以截断或摘要替代正文。该方式沿用同一授权与账本，不减少必读；
   无需切换时继续原cursor，不为切换重读已保留正文或完整别名。
   等待仍在运行的工具时采用与预计耗时相称的10—30秒等待（保持操作者可见的进度），
   避免连续1秒轮询：每次模型往返都重带上下文，空输出也会消耗累计预算。
   CLI 回退时，大体积正文使用 `zf artifact read --attempt <本次attempt> --required` 的有界分页，
   完整读取每页 `items[].content`，按 `next_cursor` 继续直到为空；相同正文的 aliases
   已分别鉴权和记账，无须按别名重复阅读。按上述有界批读方法减少往返；工具输出
   预算较小时降低 `--pages` 或使用 `--page-bytes 2048`，截断时补读缺失正文，
   不把全部页合并成超大输出。读取收据不证明模型理解；
   未读完继续读取，不据此提交产品失败或要求删除必读来源。
3. Read the admitted Impl self-check. Reuse a passing command receipt only when
   the briefing marks it reusable for the exact target commit and command
   digest. Do not rerun that identical deterministic command merely to produce
   another receipt. A stale/different-target receipt is evidence only, not a
   reusable result.
   命令原文是绑定合同经 JSON/YAML 解析后的字符串，不是展示转义。按 command ID
   取值并直接传给执行 API（如 `subprocess.run(command, shell=True, ...)`），不要把
   序列化展示手抄到另一层 shell 字符串。记录实际命令值/摘要；认定合同命令错误前，
   先与冻结快照解码值逐字核对。转录错误应修正调用，不能要求 Planner 改动正确合同。
4. Add independent acceptance, regression, integration, browser, provider, or
   packaging probes required by the task's risk and verification tier. Receipt
   reuse never waives semantic AC review or an independent high-risk probe.
5. Task Verify adjudicates `impl_self_check` and `task_verify` criteria;
   Candidate Verify covers the non-human criteria in its frozen contract. With
   `candidate_reader_scope`, the assigned rows are this Reader's responsibility.
   Preserve rows
   owned by `candidate_verify`, `human`, or another later layer as
   `not_applicable`; do not claim them passed and do not reject/block the Task
   because their downstream evidence does not exist yet. Run only commands
   owned by this stage and, for `impl_self_check` / `task_verify`, produced by
   this Task (`producer_task_id` is empty or equals the active Task). For
   `e2e` / `real_e2e` owned here, inspect the receipt's runner and method
   identity and confirm that the command exercised the contract's real
   application, browser, provider, or simulation path. An analytical model,
   fixture replay, or mock-only run is not equivalent unless the contract
   explicitly authorizes it.
   `not_applicable` 只表示当前阶段不签收该行，不改变 canonical mandatory 属性，
   不可计入候选/产品通过。核对 `tdd-evidence` 中条款、测试、实现前失败及实现后通过
   的绑定；环境失败不能证明功能 RED，缺证据时明确标记未认证 TDD。
   对后续阶段验收命令，另查其程序生产者：若冻结合同把程序交付分给当前 Task，
   独立审阅实现、真实调用/断言路径、前置输入及失败传播，用允许的预检/自测核验
   程序已经可消费。固定退出的占位实现不因该命令属于 candidate_verify 就免责；
   将发现绑定本任务的交付条款，保留后续 E2E 行的 not_applicable。不能以缺少最终
   环境为由要求当前 Task 提前跑完 E2E，也不能只凭文件存在、脚本关键字或自测通过
   断言真实验收成功。生产者属于后续任务或责任未明确时，记录 owner/合同缺口交 OA，
   不扩大当前写域或凭推断新增拒绝条件。
6. Separate verifier/environment execution failure from a product rejection.
   Only a successfully executed, evidence-backed rejection enters semantic
   rework.
7. Record `reused_command_receipt_ids`, newly executed probes, exact findings,
   affected criteria, reproducible command ids, evidence refs, and the
   recommended semantic owner.
   保存探针证据时复用当前回合持久化的工具结果。先查询一次
   `zf events --index --type <provider>.hook.post_tool_use --actor <role_instance> --last 5 --json --state-dir <state_dir>`，
   只返回事件索引，再用 `--id <event_id>` 读取必要原始结果及 raw_output 引用。
   核对 actor、Run、派发 causation、命令与退出码；hook task_id 可能为空。
   当前上下文中已完整消费的正文不重复读取，保留 ID/ref 与校验事实复用。
   短输出可能只在事件正文中，没有 sidecar 不代表采集失败；若契约要求 sidecar
   却缺失，应报告具体约束，不能伪造引用。截断的输出必须消费完整 sidecar。
   对照当前 contract snapshot 的 `evidence_contract` 和声明输出逐项核验本阶段义务；
   如接受等价证据，注明合同依据及对应关系。不能只检查 AC/命令就漏掉证据约束，
   也不能因后续阶段证据尚不存在而拒绝当前任务。
   核验 PRD 独立评审、Owner 确认、计划批准等前置流程证据时，注意事件可能早于 Task 创建，
   `task_id` 为空；`--task` 精确筛选不能证明这些事件不存在。优先按已绑定 ID/ref 查询，
   或按事件类型定位后核对 channel/thread、PRD ref/digest、计划代际及先后顺序；
   不把其他版本的评审、成员签字或仅有命令退出码当作所需批准。
   预算紧张时先收敛已完成检查的矩阵并预校验；证据确实缺失则如实阻断，不反复扩展
   历史查询直到预算耗尽，不省略独立验收或伪造通过。
   将实际发现、命令及这些引用写进已授权的 result scratch。不得虚构事件或引用其他回合，
   scratch 位于 workdir 外时，用原生 Edit/Write 或 apply_patch 更新 Kernel 声明的确切文件；
   不用 Python heredoc 或 shell 重定向写外部 scratch。Shell 的动态写入不享有该确切路径
   能力例外；被 guard 拒绝时改用授权写入工具，不扩权限、不修改或绕过 guard。
   不要为保存报告而在产品目录新增 `.verification-evidence/`、修改源码、扩张 allowed_paths，
   或直接写 runtime ledger。若当前工具没有可核对的持久化结果，明确报告证据缺失。
8. For each rejected/blocked AC, emit a structured `rework_items[]` entry with
   `rework_item_id`, `status` (`missing|incomplete|incorrect|unverified|blocked`),
   `acceptance_id`, `expected`, `observed`, `required_delta`,
   `reproduction_command_ids`, `allowed_scope`, `done_when`, `next_gate`, and
   `owner`.
   `allowed_scope`同时覆盖产品修复及其交付所需的证据更新，逐项对账原合同声明的
   evidence_contract.required；路径必须已在原合同写入范围内。不要只列源码/测试，
   使后继无法刷新本来就必须交付的证据；也不能借证据义务扩大权限。若原合同本身
   不允许必需输出，列明真正冲突交 OA 受控修订，不改合同或补造历史通过记录。
   候选冻结后外部协议或 Owner 决定使当前 Plan 无法授权所需实现时，独立核实冲突，
   保留旧/新依据和 commit。将受阻的验收行及对应 rework item 标为 blocked，
   allowed_scope 填 plan_ports:<实际工件名>，并按 verification checklist 提交 blocked
   verdict。已运行通过的行保留证据，确有实现缺陷的行保留失败；关联产品旅程同样如实记录。
9. Submit through the exact result profile and completion command in the
   briefing. Do not invent terminal events or mutate runtime truth.
   Treat content-addressed `completion-payloads/<kind>/<digest>.json` files as
   immutable input templates. When a legacy `zf emit --payload-file` command
   references such a template, copy it into your assigned workdir, complete that local JSON,
   and replace only the `--payload-file` argument with its path; preserve the
   event type, actor, state-dir and current dispatch identity. Never overwrite
   the protected template. When the command instead references an authorized
   `completion-drafts` file, edit that draft in place and preserve its path.
   For `zf result submit`, update only the current
   operation-authorized scratch using its profile's semantic schema; do not
   place a legacy event envelope there. Check the submission exit status
   before ending the turn. A transport retry does not invalidate valid same-
   target receipts: retain their original identity/time, mark reuse explicitly,
   and submit with the current retry envelope instead of rewriting receipts.
   若 briefing 提供 `zf result validate`，先运行该精确预校验命令；按结构化诊断
   原位修正同一 scratch，exit 0 后再提交。预校验不消耗 submit capability，
   不代表正式准入或产品通过；不要用反复正式 submit 代替 schema 检查。

## Product Acceptance Passes

When Candidate Verify receives a current `product_acceptance_spec`:

- Before scheduling probes, use “Parallel Candidate Testing” in `zf-harness-verification-checklist` to check frozen commands, reusable receipts, and this Reader’s acceptance responsibilities.
- 派发带 `candidate_reader_scope` 时，仅对本路条款和分配的旅程提交判词，按已渲染的模板填写本路旅程结果。需独立双查时，先从合同、精确目标和允许的探针验证，再对照其他结论。发现跨域反例时保留原文、输入、观察与证据引用，交整体验收核对。下面的全量报告规则适用于未分工的派发。
- If an execution failure prevented product evaluation, submit exactly
  `execution_status: failed` + `verdict: abstained`, retain the actual failure
  and available tool evidence, and omit `product_acceptance_report`,
  `product_acceptance_report_ref`, and `product_acceptance_report_digest`.
  Remove any unperformed report template already in scratch; an empty object,
  null, or blocked rows with invented assertion evidence are not substitutes.
  This reports an external wait, not product acceptance. If a product report is
  supplied, all its identity and evidence checks still apply. After recovery,
  independently complete the full mandatory product evaluation below.
- 首次 Candidate 查看当前索引。已签宿主收据按职责核验；合同允许本地执行的命令直接运行。如果签名合同要求在预授权容器生成指定输出、当前索引尚无该来源，记录准确命令 ID、候选 SHA、输出路径和本次查询证据。继续处理能读取的必读项，以简报中的正式结果入口移交采证。已签来源确实读不出时，另记实际读取错误。
- 环境探针（例如 Docker socket）失败时，不要等读完全部产品材料才上报环境等待。
  使用 `failure_class: verifier_execution_failure`，填写具体 `summary` 和实际失败的
  `evidence_refs`。可以引用本次实际工具调用 ID 或返回的输出/chunk ID，附原命令、
  退出码和错误；工具已提供持久 ref 时使用该 ref。不需要为同一工具失败再创建
  证据副本或查找账本 event ID。不得编造标识、将其他 attempt 的输出冒充本次
  事实；工具未提供标识时如实说明限制。未执行的 `requirement_results`、`probe_receipts`、
  `reused_command_receipt_ids` 留空，移除未执行的产品验收报告模板。保留 briefing
  绑定的身份，在授权 scratch 原位填写，执行提供的 validate/submit 命令并确认
  提交成功；只在聊天中说明失败、修改两个状态字段后结束，都不构成结果提交。
  此路径只承认执行失败，不承认产品通过或拒绝；不扩大 sandbox 权限。恢复后
  使用当前 operation 的身份继续必读材料和独立验收，不能将旧失败当作通过证据。
- 核验调度或并发要求时，先从本次 Candidate 的 `milestone-task-lifecycles` 读取 `$.summary`，按索引取对应成员的 `$.tasks[i]`。保留原 Plan generation、entry mode、真实 operation 起止事件和计时口径。任务级只读 Verify、开发后的 Task Verify 与最终 Candidate Reader 各有独立派发。工具调用回执不能独立证明一组操作的并发。缺少同一组的完整时间边界时，记录缺失的证据。
- 以派发的 `output_profile_id=candidate-verify` 识别产品验收义务。兼容流程的任务快照
  可能仍绑定 `verification_owner=task_verify`；保持该不可变身份及任务矩阵责任，
  同时完成独立的 `product_acceptance_report`。任务行的 `not_applicable` 不豁免
  产品规格中的任何 mandatory journey/assertion，也不意味着还有另一个阶段替你执行它。
- With no admitted Product Acceptance Report for the current generation,
  execute the complete mandatory journey/assertion matrix against the pinned
  candidate target.
- After semantic rework on a newer target in the same generation, start from
  the prior failed rows, inspect the implementation delta, test all impacted
  journeys, and run the minimum regression closure for unaffected journeys.
  Do not rerun unrelated expensive probes merely to inflate evidence.
- The submitted `product_acceptance_report.v1` still covers every mandatory
  journey and assertion. Every row must carry current-target evidence; reuse is
  allowed only when the briefing/admission marks a receipt reusable for that
  exact identity.
- 产品证据每项使用当前工具结果提供的 `{ref, sha256}` 描述符；事件字符串不能替代
  该结构，不伪造摘要。任务切片范围不豁免已绑定产品规格所需的跨切片只读检查。
- Deterministic product failure is semantic rework. Provider/environment
  execution failure is an external wait (`verification-result.v1`: `failed` +
  `abstained`) and must not be reported as a
  failed product journey or consume semantic rework.

## Role Boundary

- Verify independently; do not repair product code or let Impl self-report
  substitute for evidence.
- A recovery evaluator without authoritative task/dispatch/target context may
  report diagnostics only.
- Rework verification must examine the new delta and the previously failing
  evidence. Recheck open rework items, impacted ACs, and necessary regression;
  do not rerun every closed AC. A different target cannot silently satisfy the
  old attempt.
- Non-blocking suggestions remain findings, not gap tasks.
- Judge is not this role. Thin Judge consumes admitted results and does not
  inherit this wrapper.

Runtime owns schema validation, result admission/repair, attempt accounting,
affinity routing, stale/replay checks, and terminal state. This Skill owns how
to perform a meaningful independent evaluation.

## Task 范围与独立证据

以当前 attempt 输入索引定位本任务的 contract、原始约束、目标版本、验证命令和
依赖接口，完整消费 required reads；索引/命中摘要不算正文已读。Impl 自检用于
确定复核线索；仅按上述第3条复用合同允许的同版确定性收据，其他必需独立探测
仍由 Verify 执行并绑定当前 target，不能被自检替代。共享
规则必须保留失败语义、权限、边界值和跨任务接口反例；不因本任务切片较小而
缩减验收。Candidate Verify 读取本次候选派发绑定的选择；旧计划按完整包策略读取。
压缩/换会话后先核对 task/attempt/target/ref/digest，再补读当前不再掌握的正文；
`--resume` 只适用于仍能使用当前会话已交付材料时，不是记忆或理解证明。

恢复时使用当前 Verify attempt 的 `artifact recover`；检查点、Impl 历史已读和关系
命中都不能抵扣独立 Verify 必读。声明关系只定位授权正文；superseded/rejected 输入
必须交回受控重绑定路径，不能自行切到新包继续验收。

`artifact recover` 的 `authorizes_execution=false` 表示报告本身不授予执行权限，
不是对当前合法派发的否决；`current_memory=unknown` 和 `required_scope_count`
范围总数不会因读取变为已知或零。不要等这些字段变化或检查点自动出现。先核验当前
身份/租约/版本及真实暂停要求，再补足缺失必读和遗忘正文，按当前角色推进检查；
来源不可读或需要重绑定仍走受控恢复。历史收据不能证明当前理解。

## 受控宿主测试回执

先核对冻结合同与 reusable_command_receipts：允许复用的同版确定性命令沿现有
reused_command_receipt_ids 明确引用，不伪称本次独立执行，也不因其沙箱重跑失败
否定有效宿主事实。其余必需命令无法执行时报告技术阻塞，不修改权限或删除验收。
操作员可针对该已结束的 Verify operation 审阅并执行原合同命令，保留独立的一次宿主
采证。恢复时核对账本 `runtime.action.attempt.completed`、receipt_ref/output_ref摘要、
Run/Task/合同、固定 target、命令、source_stable与退出码，并重新独立审查业务断言。
如需新探测仍提出具体需求；不能用 Impl 的宿主回执冒充 Verify 自己的独立执行证据。
结果按真实回执注明 execution_origin：人工授权为 operator_authorized_host，预授权
容器为 preauthorized_container；保留原执行身份，新结果使用当前派发身份。命令
reusable=false 限制的是 Impl 命令缓存抵扣，不能据此抹去当前候选恢复链上内核授权
执行的独立宿主事实。多路 Reader 或受控接续消费这些事实时，仍须逐项核对候选、
合同、命令、授权、来源与摘要，注明引用而非声称亲自重跑；仅同 Run 或退出码为零
不足以通过验收。历史缺证结论与新收据并列保留，独立判断缺口是否已补足；分歧交
给有权语义角色裁决，不擅自扩大原始验收范围。宿主动作不发 test.passed/task.done，
也不代替 Verify/Judge 的语义判断。
