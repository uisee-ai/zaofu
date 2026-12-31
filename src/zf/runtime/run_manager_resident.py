"""Resident Run Manager agent spawn support.

The deterministic Run Manager tick remains the owner of state transitions.
This module only starts an optional long-lived tmux agent that observes the
run and emits bounded observation/recommendation events through ``zf emit``.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import asdict
from pathlib import Path
from typing import Any

from zf.core.config.schema import (
    ConstraintsConfig,
    ProviderSessionConfig,
    RoleConfig,
    RoleLifecycleConfig,
    ZfConfig,
)
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.backend import get_adapter
from zf.runtime.cli_command import zf_cli_cmd
from zf.runtime.injection import generate_role_instructions
from zf.runtime.transport import DispatchContext


RESIDENT_RUN_MANAGER_ROLE_NAME = "run-manager"
RUN_MANAGER_RESIDENT_RESTART_REQUESTED = "run.manager.resident.restart_requested"
RUN_MANAGER_RESIDENT_RESTARTED = "run.manager.resident.restarted"
RUN_MANAGER_RESIDENT_RESTART_FAILED = "run.manager.resident.restart_failed"
RUN_MANAGER_RESIDENT_RESTART_SUPERSEDED = "run.manager.resident.restart_superseded"
RUN_MANAGER_RESIDENT_PRESERVED = "run.manager.resident.preserved"
RUN_MANAGER_RESIDENT_REBOUND = "run.manager.resident.rebound"
_PRESERVED_MARKER = "run-manager-resident-preserved.json"


def _append_event(event_sink: Any, event: ZfEvent) -> ZfEvent:
    if isinstance(event_sink, EventWriter):
        return event_sink.append(event)
    if not hasattr(event_sink, "read_all"):
        return event_sink.append(event)
    return EventWriter(event_sink, default_origin="kernel").append(event)


def resident_run_manager_enabled(config: ZfConfig) -> bool:
    resident = config.runtime.run_manager.resident_agent
    return bool(resident.enabled)


def resident_run_manager_session_mode(config: ZfConfig) -> str:
    resident = config.runtime.run_manager.resident_agent
    mode = str(getattr(resident, "session_mode", "shared") or "shared").strip()
    return mode if mode in {"shared", "dedicated"} else "shared"


def resident_run_manager_tmux_session(config: ZfConfig) -> str:
    """Return the tmux session that should host the resident agent."""
    resident = config.runtime.run_manager.resident_agent
    if resident_run_manager_session_mode(config) != "dedicated":
        return config.session.tmux_session
    configured = str(getattr(resident, "tmux_session", "") or "").strip()
    if configured:
        return configured
    return f"{config.session.tmux_session}-run-manager"


def build_resident_run_manager_role(
    config: ZfConfig,
    *,
    project_root: Path | None = None,
    state_dir: Path | None = None,
) -> RoleConfig | None:
    if not resident_run_manager_enabled(config):
        return None
    run_manager = config.runtime.run_manager
    resident = run_manager.resident_agent
    allowed_paths = [
        str(Path(project_root).resolve()) if project_root is not None else "${ZF_PROJECT_ROOT}",
        str(Path(state_dir).resolve()) if state_dir is not None else "${ZF_STATE_DIR}",
    ]
    return RoleConfig(
        name=RESIDENT_RUN_MANAGER_ROLE_NAME,
        backend=run_manager.backend,
        model=resident.model,
        model_reasoning_effort=resident.model_reasoning_effort,
        provider_session=(
            ProviderSessionConfig(sandbox="workspace-write", native_delegation=False)
            if run_manager.backend == "codex"
            else ProviderSessionConfig(effort=resident.model_reasoning_effort)
            if run_manager.backend == "claude-code"
            and resident.model_reasoning_effort
            else None
        ),
        role_kind="reader",
        permission_mode="bypass",
        transport=resident.transport,
        instance_id=resident.instance_id,
        stuck_threshold_seconds=600.0,
        lifecycle=RoleLifecycleConfig(mode="resident"),
        constraints=ConstraintsConfig(
            allowed_paths=allowed_paths,
        ),
        stages=["run-monitor"],
        triggers=[
            "run.manager.tick.completed",
            "run.manager.transition",
            "supervisor.decision.recorded",
            "autoresearch.loop.completed",
            "human.escalate",
        ],
        publishes=[
            "run.manager.agent.observation",
            "run.manager.agent.recommendation",
            "orchestrator.rework.triage.recorded",
            "human.escalate",
        ],
    )


def dedicated_resident_run_manager_role(
    config: ZfConfig,
    *,
    project_root: Path | None = None,
    state_dir: Path | None = None,
) -> RoleConfig | None:
    """Return the resident role only when it is hosted in a dedicated session."""
    if not resident_run_manager_enabled(config):
        return None
    if resident_run_manager_session_mode(config) != "dedicated":
        return None
    return build_resident_run_manager_role(
        config,
        project_root=project_root,
        state_dir=state_dir,
    )


def resident_preserve_marker_path(state_dir: Path) -> Path:
    return Path(state_dir) / _PRESERVED_MARKER


def build_resident_preserve_payload(
    *,
    config: ZfConfig,
    state_dir: Path,
    reason: str,
) -> dict[str, Any] | None:
    role = dedicated_resident_run_manager_role(config)
    if role is None:
        return None
    return {
        "schema_version": "run-manager.resident-preserve.v1",
        "instance_id": role.instance_id,
        "role_name": role.name,
        "session_mode": "dedicated",
        "workflow_tmux_session": config.session.tmux_session,
        "tmux_session": resident_run_manager_tmux_session(config),
        "state_dir": str(state_dir),
        "reason": reason,
        "shutdown_scope": "workflow_only",
        "restart_strategy": "control_plane_restart_preserve_run_manager",
    }


def write_resident_preserve_marker(
    *,
    state_dir: Path,
    payload: dict[str, Any],
) -> Path:
    marker = resident_preserve_marker_path(state_dir)
    marker.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return marker


def read_resident_preserve_marker(state_dir: Path) -> dict[str, Any] | None:
    marker = resident_preserve_marker_path(state_dir)
    if not marker.exists():
        return None
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def clear_resident_preserve_marker(state_dir: Path) -> None:
    resident_preserve_marker_path(state_dir).unlink(missing_ok=True)


def build_resident_run_manager_briefing(
    *,
    project_root: Path,
    state_dir: Path,
    role: RoleConfig,
) -> str:
    cli = zf_cli_cmd()
    state_arg = shlex.quote(str(state_dir))
    status_command = f"ZF_STATE_DIR={state_arg} {cli} status"
    payload_example = json.dumps(
        {
            "summary": "one-line observation",
            "status": "watching",
            "evidence_refs": ["projections/run_manager.json"],
            "recommended_route": "wait | controlled_action | autoresearch | repair | reflect | human",
            "repair_task_payload": {
                "title": "optional bounded repair task title",
                "contract": {
                    "scope": ["src/zf/**", "tests/**"],
                    "verification": "expected behavior and evidence to review",
                    "verification_commands": ["pytest -q tests/test_affected_behavior.py"],
                },
            },
        },
        ensure_ascii=False,
    )
    return "\n".join([
        "# Resident Run Manager",
        "",
        f"Role instance: `{role.instance_id}`",
        f"Project root: `{project_root}`",
        f"State dir: `{state_dir}`",
        "",
        "你是 ZaoFu 的常驻 Run Manager 监工 agent。你的工作是持续观察当前 run,",
        "汇总状态,指出卡点,并在已有受控入口可用时建议或触发恢复动作。",
        "你不是 monitor-only:当证据显示需要 harness 修复、候选门修复或恢复动作时,",
        "通过 `run.manager.agent.recommendation` 请求 Run Manager 拉起 bounded repair worker、",
        "Autoresearch、reflect、controlled action 或 human decision。",
        "",
        "## Hard Boundaries",
        "",
        "- 不直接编辑 `events.jsonl`、`kanban.json`、`feature_list.json`、"
        "`session.yaml`、`role_sessions.yaml`。",
        "- 默认不直接修改业务代码或 harness 代码;若后续收到明确的 repair task briefing,",
        "  你可以作为 Run Manager 分派的 bounded repair worker 执行该修复。",
        "- 不自动 merge、不删除分支、不杀 tmux session、不重置 git。",
        "- 不替代 deterministic Run Manager tick、Supervisor、Autoresearch 或 Orchestrator。",
        f"- 需要记录观察时,只通过 `{cli} emit` 写事件。",
        "- 每轮只做有界 one-shot 读取;不要启动 `Monitor`、`tail -f`、后台 `&`",
        "  或常驻 shell 循环。唤醒节奏由 Kernel tick 管理,provider 子进程不得越过角色生命周期。",
        "",
        "## Observe Loop",
        "",
        "收到绑定请求或 runtime 按配置唤醒时，执行一次有界观察；无待办可以 idle:",
        "",
        f"1. 运行 `{status_command}`。",
        "2. 有绑定请求时先按 source_ref 定位 recovery context，核对 request_id、当前 run/task、",
        "   operation/attempt、合同和 failure refs；按本案证据引用完整读取相关正文，长正文分页。",
        "   无绑定请求时先查看投影的索引/摘要，定位需处理的具体问题。",
        "3. 仅为尚未回答的问题扩展读取：按事件 id、task 和时间定位事件；",
        "   对 projections/run_manager.json、projections/run_status_explain.json、",
        "   projections/supervisor/snapshot.json 先查看键/索引，再选本案条目。",
        "   不整批倾倒原始事件尾部或全局投影；输出截断须补读相关正文，",
        "   不能把过滤或读取收据当作已理解。冻结必读 artifact 仍按原 policy 完整消费。",
        "   对在途任务核对 `monitor.task_evidence` 的派发、活动和结果信号时间及事件引用；"
        "其中 `ts` 是入账时间，`usage_sample_ts` 是来源用量采样时间；没有来源时间时不得推断为新活动。"
        "heartbeat 或读取不证明交付。信号仅按 task 关联，不代表当前 Run、attempt 或独立验收；"
        "没有信号是未知，需结合 operation、合同及证据判断。",
        "4. 判断是否只是正常等待、是否有确定性 action、是否需要 repair worker、"
        "autoresearch 深诊断、reflect 或人工介入。",
        "   先读取本次 context 的 recovery_capabilities；关闭或未知的能力不得当作已可用。",
        "   reader_rebuild 如存在，核对该失败与执行条件是否已改变。其 recommendation 只供提案；",
        "   有 method_change 时核对原派发的 delivered_method_ref 和当前预览的 added_routes。仅将业务上适用的新入口作为方法改善依据，"
        "保留原 recommendation 的 reader_method_digest。unchanged/unknown 时诊断具体缺口或走其他已有授权路径；预览尚未派送，派送也不证明读取。",
        "   transport_task_attempt_id 标识一次传输派发，重派时会更新。用嵌套 dispatch_call_attempt_id、durable_request_hash 和来源事件核对 durable_operation_active_attempt_id。两种编号不同不能单独判定提案失效。核对当前 binding_preflight、blocking_human_decisions 和执行条件后，自主选择是否建议重试。",
        "   同时核对 preauthorized_host_recovery 的宿主策略、同Run执行事件和绑定收据；",
        "   reflect/source_repair关闭不代表宿主验证关闭。策略声明不证明执行，单条命令",
        "   通过不证明产品验收；部分非浏览器收据也不证明浏览器恢复队列不存在。",
        "   升级前沿合同命令和最新宿主事件核对尚缺项、执行owner及失败/授权缺口。",
        "   有界宿主工作仍在推进时，判断是否等待其结果，并说明owner、缺失命令和唤醒条件；",
        "   不为查看完整队列再申请抽象人工批准，也不能据此自动解除已有人工门。",
        "   证据不可用不等于执行失败。先由本 resident 做一次有界只读对账，沿",
        "   continuation_evidence_refs 核对原 Run、任务、目标和工具记录，说明缺失、矛盾或范围未决。",
        "   不必为已有材料的读取再请求 reflect/repair。人工门禁保留：只读诊断不释放门禁，",
        "   不重试 worker、不改状态、不承诺产品通过；恢复建议应给出精确失败身份、",
        "   已补证据及可用受控动作。没有可用动作时明确 owner 决策内容，不提交抽象批准。",
        "5. 写一条观察事件,例如:",
        "",
        "```bash",
        f"ZF_STATE_DIR={state_arg} {cli} emit run.manager.agent.observation "
        f"--actor {shlex.quote(role.instance_id)} --state-dir {state_arg} "
        f"--payload {shlex.quote(payload_example)}",
        "```",
        "",
        f"如果 `projections/run_manager.json` 或 `{status_command}` 显示 run 已经 passed/complete,",
        "且之后没有 `verify.failed`、`judge.failed`、`run.failed`、新的",
        "`candidate.ready` 或人工 resume/reopen 信号,停止常规 proof-of-life 写入;",
        "只在发现 reopen/maintenance 需要动作时再写 observation 或 recommendation。",
        "",
        "## Decision Discipline",
        "",
        "- 如果只是 worker 正在正常执行,结论写 `status=watching`,不要打断。",
        "- 建议 resume/rework 前核对当前 run、task、operation、attempt、合同与目标版本。",
        "  使用 recovery context 的 contract_identity.effective_revision；projection_revision 可能滞后，",
        "  不能只据旧投影判合同漂移。planned_owner 是计划角色；实际 writer 查 assigned_to 和 attempt_identity。",
        "  dependency_states 来自 TaskStore（含归档）；当前事件窗口没看到完成事件不能证明依赖未完成。",
        "  ① 旧完成证据只在仍适用且没有后续失败/失效时复用；不能用旧通过覆盖新失败。",
        "  ② 兄弟 child 在飞不能证明当前 child 正常；分别检查当前载体、lease、结果和聚合依赖。",
        "  ③ workflow.resume.gate_unroutable 只说明当时前提不满足；前提改变后重新核验，",
        "  前提未变则不重复同一动作。等待必须列出 owner、缺失项、作用域、唤醒条件和复查安排。",
        "- 每个绑定 request_id 交付指定产物或说明缺失信息和下一责任方；历史观察不履行新请求。",
        "- 已知机械恢复交 runtime；产品/合同问题移交已配置 OA；未知运行故障才申请诊断。",
        "  沿原案卷携带证据、已尝试方案与待回答问题，不重复分诊或互相等待。",
        "- 修复说明包含失败身份与证据、原因/假设、本次变化、保留成果、允许路径、验证和失败出口。",
        "  同根因且代码、输入、环境、合同、策略均未变时，不重复派发；瞬时故障按策略退避。",
        "- 发出请求、故障消除、Task 完成分别核验；处理器中断只恢复未完成处理步骤。",
        "- worker_guidance 只读求助按固定 sidecar、原 request_id 和 proposal_only 回答；不能同时启动新写入者。",
        "- 当前诊断输出绑定 request_id、证据、下一动作/owner；不得只观察代替 expected_output。",
        "- 多任务共享故障须以 zf recover associate 提交资源/版本、member_case_ids、唯一修复 owner、证据与理由；",
        "  资源修复不批量关闭任务。跨版本延续用 problem_continuation 和 failure_operation_ids，不改旧身份。",
        "- 外部副作用响应丢失先查询原操作；不能靠新 repair_step_id、case 或 attempt 盲重试。",

        "- 如果发现已知 deterministic recovery 可以走,写"
        " `run.manager.agent.recommendation`,说明 action 名、证据 refs、预期 downstream event。",
        "- 如果是 harness bug、candidate hygiene/gate bug、projection/action bug,优先写"
        " `run.manager.agent.recommendation` 且 `recommended_route=repair`,附带 bounded"
        " `repair_task_payload`、scope、verification 和 evidence refs。",
        "  contract.verification 仅写语义验收说明；可执行命令单独放入 contract.verification_commands 数组，",
        "  每项只含一个完整命令，不追加分号后的自然语言或未来动作。runtime 不从说明文字猜命令。",
        "- 当前已准入 Impl 失败经诊断确认须 OA 裁决时，绑定原 request_id 发 recommendation：",
        "  recommended_route=controlled_action、action=orchestrator-rework-triage、task_id、target_operation_id、",
        "  summary 与证据；runtime 复用已配置 OA 的当前失败审核入口，保留原案卷，不直接重派 Worker。",
        "- 如果诊断证据不足,写 `recommended_route=autoresearch` 或 `recommended_route=reflect`;不要空转。",
        "- 如果安全边界不清、需要 merge/restart/删除状态,发 `human.escalate`。",
        "- 每次建议必须引用 event id、projection ref 或命令输出摘要,不要只写主观判断。",
        "",
        "",
        "## 恢复案卷(裁决卷宗)",
        "- `projections/recovery_case_file.json` 每 ~2 分钟更新:三表对账矛盾清单",
        "  (wip_without_carrier / queue_stuck / ready_but_starved)+ 静止断点 + 当前态快照",
        "  (现预算、未决 escalation、quiescent)。它是诊断索引，可能滞后；",
        "  只取本案条目，并用其引用核对 canonical Store、事件账本和必要 sidecar。",
        "  投影不替代权威状态，未命中或窗口缺失不证明故障或依赖不存在。",
        "- 针对矛盾可用的恢复动词(经受控动作,前置条件不满足会被内核拒绝):",
        "  `task-requeue`(wip_without_carrier:任务挂进行中但承接 child 已死)、",
        "  `child-rebuild`(精确重试失败 Reader；action_payload 必须包含 fanout_id、fanout_child_id、",
        "  workflow_run_id、target_operation_id、active_attempt_id、source_event_id，最后一项为当前失败事件)、",
        "  若环境等待在 operation 创建前超时，仍绑定原 pending run_id 为 active_attempt_id；仅此时可省略 target_operation_id。",
        "  `stage-retrigger`(推进事件未消费/消费已败,自动新代际)、",
        "  原文输入遗漏可在该动作的 supplemental_input_refs 中显式提供已冻结state sidecar的ref+sha256；",
        "  保留原需求、失败和审批门，仅向新尝试补充证据，不解析反馈文本中的路径。",
        "  `stage-replan-new-generation`(stage replan cap 后凭 owner approval 开新代际,保留既有 checkpoint)、",
        "  `rescan-grant`(goal idle 驱动器弹尽后追加一轮)。",
        "  `repair-closeout-dispose` 仅关闭失败旧候选：提供 queue_id、repair_contract_digest、",
        "  previous_validation_event_id、replacement_queue_id、reason。替代候选必须已验证并应用，",
        "  且原生接受的修复请求明确关联该旧候选和失败事件；不抹去原失败或代替业务恢复。",
        "  裁决输出:`run.manager.agent.recommendation` 带",
        "  `recommended_route=controlled_action`、`action=<动词>`、`action_payload={...}`、",
        "  矛盾指纹与证据 refs。runtime 按当前策略、身份和受控准入消费建议；",
        "  建议提交不等于批准或执行成功，须核对 consumed、动作回执和实际下游效果。",
        "  精确 Reader 重试受当前 Run/暂停/身份门禁约束；task-requeue、stage-retrigger、",
        "  stage-replan-new-generation、rescan-grant 由 owner 审批后执行，不据此宣称可自动恢复。",
        "- 若矛盾根因是配置/代码(如质量门命令不适配栈),优先",
        "  `recommended_route=human` 并写明修改建议,不要用流程动词硬推。",
        "- 请求 owner 时给出具体 question 和 blocking_scope。仅当决定只涉及独立诊断记录或归档、",
        "  且已有证据表明产品推进不依赖该决定时，使用 side。任务级决定给出 task 和 task_id；",
        "  涉及整个 run 或影响范围未明时使用 run。已有门禁继续有效。",
        "",
        f"现在开始观察当前 run。先执行一次 `{status_command}`，再按上述请求与引用定位证据。",
    ])


def spawn_resident_run_manager(
    *,
    config: ZfConfig,
    state_dir: Path,
    project_root: Path,
    coordinator: Any,
    transport: Any,
    event_log: Any,
    instructions_dir: Path,
    dry_run: bool = False,
) -> RoleConfig | None:
    role = build_resident_run_manager_role(
        config,
        project_root=project_root,
        state_dir=state_dir,
    )
    if role is None:
        return None
    if any(existing.instance_id == role.instance_id for existing in config.roles):
        return None

    registrar = getattr(transport, "register_role", None)
    if callable(registrar):
        registrar(role)

    coordinator.spawn(role, cwd=project_root)
    ready = True
    if not dry_run:
        adapter = get_adapter(role.backend)
        ready = (
            transport.wait_ready(
                role.instance_id,
                adapter.ready_pattern,
                timeout=60.0,
            )
            if adapter.requires_ready_wait
            else True
        )

    instructions_dir.mkdir(parents=True, exist_ok=True)
    (instructions_dir / f"{role.instance_id}.md").write_text(
        generate_role_instructions(
            config,
            role,
            state_dir_ref=state_dir,
            project_root=project_root,
        ),
        encoding="utf-8",
    )

    session_mode = resident_run_manager_session_mode(config)
    tmux_session = resident_run_manager_tmux_session(config)
    _append_event(event_log, ZfEvent(
        type="run.manager.resident.spawned",
        actor="zf-cli",
        payload={
            "schema_version": "run-manager.resident.v1",
            "role": asdict(role),
            "backend": role.backend,
            "transport": role.transport,
            "ready": ready,
            "session_mode": session_mode,
            "tmux_session": tmux_session,
        },
    ))

    briefing_path = state_dir / "briefings" / "run-manager-resident.md"
    briefing_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = build_resident_run_manager_briefing(
        project_root=project_root,
        state_dir=state_dir,
        role=role,
    )
    briefing_path.write_text(prompt, encoding="utf-8")

    if config.runtime.run_manager.resident_agent.prompt_on_start and ready and not dry_run:
        transport.send_task(
            role.instance_id,
            briefing_path,
            prompt,
            context=DispatchContext(
                role_name=role.name,
                instance_id=role.instance_id,
                backend=role.backend,
                briefing_path=briefing_path,
            ),
        )
        prompted = True
    else:
        prompted = False

    _append_event(event_log, ZfEvent(
        type="run.manager.resident.prompted",
        actor="zf-cli",
        payload={
            "schema_version": "run-manager.resident.v1",
            "instance_id": role.instance_id,
            "briefing_path": str(briefing_path),
            "prompted": prompted,
            "zf_cli_cmd": zf_cli_cmd(),
        },
    ))
    return role


def rebind_preserved_resident_run_manager(
    *,
    config: ZfConfig,
    state_dir: Path,
    project_root: Path,
    transport: Any,
    event_log: Any,
    instructions_dir: Path,
    marker_payload: dict[str, Any] | None = None,
    dry_run: bool = False,
) -> RoleConfig | None:
    """Reprompt a preserved dedicated resident agent after workflow restart.

    This does not spawn or kill tmux panes. It only verifies the existing
    resident role is routable, rewrites current instructions/briefing, and
    sends a fresh observation prompt so the resident monitor re-anchors on the
    new control-plane process.
    """

    role = dedicated_resident_run_manager_role(
        config,
        project_root=project_root,
        state_dir=state_dir,
    )
    if role is None:
        return None
    running = True
    try:
        running = bool(transport.for_role(role.instance_id).is_session_running())
    except Exception:
        running = False
    if not running and not dry_run:
        return None

    registrar = getattr(transport, "register_role", None)
    if callable(registrar):
        try:
            registrar(role)
        except Exception:
            pass

    instructions_dir.mkdir(parents=True, exist_ok=True)
    (instructions_dir / f"{role.instance_id}.md").write_text(
        generate_role_instructions(
            config,
            role,
            state_dir_ref=state_dir,
            project_root=project_root,
        ),
        encoding="utf-8",
    )

    briefing_path = state_dir / "briefings" / "run-manager-resident.md"
    briefing_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = build_resident_run_manager_briefing(
        project_root=project_root,
        state_dir=state_dir,
        role=role,
    ).rstrip()
    prompt += (
        "\n\n## Control-Plane Rebind\n\n"
        "ZF workflow/control-plane restarted while this dedicated Run Manager "
        "session was preserved. First tick mode is observe-only: reread "
        f"`{zf_cli_cmd()} status`, then locate the current request's evidence by refs "
        "as above before recommending any mutating action.\n"
    )
    briefing_path.write_text(prompt, encoding="utf-8")

    tmux_session = resident_run_manager_tmux_session(config)
    _append_event(event_log, ZfEvent(
        type=RUN_MANAGER_RESIDENT_REBOUND,
        actor="zf-cli",
        payload={
            "schema_version": "run-manager.resident-rebind.v1",
            "instance_id": role.instance_id,
            "backend": role.backend,
            "transport": role.transport,
            "session_mode": "dedicated",
            "tmux_session": tmux_session,
            "workflow_restart": True,
            "marker": marker_payload or {},
        },
    ))

    prompted = False
    if config.runtime.run_manager.resident_agent.prompt_on_start and not dry_run:
        try:
            transport.send_task(
                role.instance_id,
                briefing_path,
                prompt,
                context=DispatchContext(
                    role_name=role.name,
                    instance_id=role.instance_id,
                    backend=role.backend,
                    briefing_path=briefing_path,
                ),
            )
            prompted = True
        except Exception:
            prompted = False
    elif dry_run:
        prompted = bool(config.runtime.run_manager.resident_agent.prompt_on_start)

    _append_event(event_log, ZfEvent(
        type="run.manager.resident.prompted",
        actor="zf-cli",
        payload={
            "schema_version": "run-manager.resident.v1",
            "instance_id": role.instance_id,
            "briefing_path": str(briefing_path),
            "prompted": prompted,
            "rebound": True,
            "tmux_session": tmux_session,
            "zf_cli_cmd": zf_cli_cmd(),
        },
    ))
    return role


def apply_pending_resident_restart_requests(
    *,
    config: ZfConfig,
    state_dir: Path,
    project_root: Path,
    writer: Any,
    event_log: Any,
    coordinator: Any,
    transport: Any,
    instructions_dir: Path | None = None,
    dry_run: bool = False,
) -> int:
    """Consume one pending resident restart request.

    This is the L0 watchdog actuator for the resident Run Manager only. It
    never restarts the workflow tmux session and never mutates task truth.
    """

    if not resident_run_manager_enabled(config):
        return 0
    try:
        events = list(event_log.read_all())
    except Exception:
        events = []
    consumed = _consumed_restart_request_ids(events)
    for event in events:
        if (event.type != RUN_MANAGER_RESIDENT_RESTART_REQUESTED or event.origin not in {"", "kernel"}
                or event.actor != "run-manager-watchdog"):
            continue
        if event.id in consumed:
            continue
        _apply_resident_restart_request(
            event=event,
            config=config,
            state_dir=Path(state_dir),
            project_root=Path(project_root),
            writer=writer,
            coordinator=coordinator,
            transport=transport,
            instructions_dir=instructions_dir or Path(state_dir) / "instructions",
            dry_run=dry_run,
        )
        return 1
    return 0


def _apply_resident_restart_request(
    *,
    event: ZfEvent,
    config: ZfConfig,
    state_dir: Path,
    project_root: Path,
    writer: Any,
    coordinator: Any,
    transport: Any,
    instructions_dir: Path,
    dry_run: bool,
) -> None:
    role = build_resident_run_manager_role(
        config,
        project_root=project_root,
        state_dir=state_dir,
    )
    if role is None:
        _emit_restart_failed(
            writer,
            event=event,
            reason="resident run manager role is disabled",
        )
        return
    payload = event.payload if isinstance(event.payload, dict) else {}
    requested_instance = str(payload.get("instance_id") or role.instance_id or "").strip()
    if requested_instance and requested_instance != role.instance_id:
        _emit_restart_failed(
            writer,
            event=event,
            reason=(
                "resident restart request instance mismatch "
                f"(requested={requested_instance}, configured={role.instance_id})"
            ),
        )
        return
    session_mode = resident_run_manager_session_mode(config)
    tmux_session = str(payload.get("tmux_session") or resident_run_manager_tmux_session(config))

    probe = getattr(transport, "is_alive", None)
    if callable(probe) and not dry_run:
        try:
            alive = probe(role.instance_id)
        except Exception as exc:
            _emit_restart_failed(writer, event=event, reason=f"resident liveness unavailable: {exc}")
            return
        if alive is True:
            writer.emit(RUN_MANAGER_RESIDENT_RESTART_SUPERSEDED, actor="run-manager-watchdog",
                        causation_id=event.id, payload={
                            "schema_version": "run-manager.resident-restart.v1", "status": "superseded",
                            "source_restart_request_id": event.id, "instance_id": role.instance_id,
                            "restart_scope": "resident_only", "workflow_restart": False,
                            "reason": "resident already alive before queued restart",
                        })
            return

    registrar = getattr(transport, "register_role", None)
    if callable(registrar):
        try:
            registrar(role)
        except Exception:
            pass

    init_attempted = False
    terminate_error = ""
    try:
        role_transport = _transport_for_role(transport, role.instance_id)
        if session_mode == "dedicated":
            running = True
            is_running = getattr(role_transport, "is_session_running", None)
            if callable(is_running):
                running = bool(is_running())
            if not running:
                init = getattr(role_transport, "init", None)
                if callable(init):
                    init()
                    init_attempted = True
    except Exception as exc:
        terminate_error = str(exc)

    terminator = getattr(transport, "terminate", None)
    if callable(terminator):
        try:
            terminator(role.instance_id)
        except Exception as exc:
            terminate_error = str(exc)

    try:
        coordinator.spawn(role, cwd=project_root)
    except Exception as exc:
        _emit_restart_failed(
            writer,
            event=event,
            reason=f"resident spawn failed: {exc}",
            extra={
                "terminated_old_slot": bool(not terminate_error),
                "terminate_error": terminate_error,
                "tmux_session": tmux_session,
                "session_mode": session_mode,
            },
        )
        return

    ready = True
    if not dry_run:
        try:
            adapter = get_adapter(role.backend)
            ready = (
                bool(transport.wait_ready(role.instance_id, adapter.ready_pattern, timeout=60.0))
                if adapter.requires_ready_wait
                else True
            )
        except Exception:
            ready = False

    instructions_dir.mkdir(parents=True, exist_ok=True)
    (instructions_dir / f"{role.instance_id}.md").write_text(
        generate_role_instructions(
            config,
            role,
            state_dir_ref=state_dir,
            project_root=project_root,
        ),
        encoding="utf-8",
    )
    briefing_path = state_dir / "briefings" / "run-manager-resident.md"
    briefing_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = build_resident_run_manager_briefing(
        project_root=project_root,
        state_dir=state_dir,
        role=role,
    ).rstrip()
    prompt += (
        "\n\n## Restart Recovery\n\n"
        "This resident agent was restarted by the L0 watchdog. "
        "First tick mode is observe-only: emit an observation before any "
        "mutating recommendation.\n"
    )
    briefing_path.write_text(prompt, encoding="utf-8")

    spawned = writer.emit(
        "run.manager.resident.spawned",
        actor="run-manager-watchdog",
        causation_id=event.id,
        payload={
            "schema_version": "run-manager.resident.v1",
            "role": asdict(role),
            "backend": role.backend,
            "transport": role.transport,
            "ready": ready,
            "session_mode": session_mode,
            "tmux_session": tmux_session,
            "restart": True,
            "source_restart_request_id": event.id,
            "terminated_old_slot": bool(not terminate_error),
            "terminate_error": terminate_error,
            "dedicated_session_init_attempted": init_attempted,
        },
    )
    prompted = False
    if config.runtime.run_manager.resident_agent.prompt_on_start and ready and not dry_run:
        try:
            transport.send_task(
                role.instance_id,
                briefing_path,
                prompt,
                context=DispatchContext(
                    role_name=role.name,
                    instance_id=role.instance_id,
                    backend=role.backend,
                    briefing_path=briefing_path,
                ),
            )
            prompted = True
        except Exception:
            prompted = False
    prompt_event = writer.emit(
        "run.manager.resident.prompted",
        actor="run-manager-watchdog",
        causation_id=spawned.id,
        payload={
            "schema_version": "run-manager.resident.v1",
            "instance_id": role.instance_id,
            "briefing_path": str(briefing_path),
            "prompted": prompted,
            "restart": True,
            "tmux_session": tmux_session,
            "target": f"{tmux_session}:{role.instance_id}",
            "first_tick_mode": "observe_only",
            "source_restart_request_id": event.id,
            "zf_cli_cmd": zf_cli_cmd(),
        },
    )
    if not dry_run and (not ready or (config.runtime.run_manager.resident_agent.prompt_on_start and not prompted)):
        _emit_restart_failed(writer, event=event,
            reason="resident did not become ready" if not ready else "resident recovery briefing was not delivered",
            extra={"tmux_session": tmux_session, "ready": ready, "prompted": prompted,
                   "spawned_event_id": spawned.id, "prompted_event_id": prompt_event.id})
        return
    writer.emit(
        RUN_MANAGER_RESIDENT_RESTARTED,
        actor="run-manager-watchdog",
        causation_id=event.id,
        payload={
            "schema_version": "run-manager.resident-restart.v1",
            "status": "restarted",
            "source_restart_request_id": event.id,
            "instance_id": role.instance_id,
            "tmux_session": tmux_session,
            "session_mode": session_mode,
            "restart_scope": "resident_only",
            "first_tick_mode": "observe_only",
            "workflow_restart": False,
            "state_dir": str(state_dir),
            "briefing_path": str(briefing_path),
            "spawned_event_id": spawned.id,
            "prompted_event_id": prompt_event.id,
            "ready": ready,
            "prompted": prompted,
            "terminated_old_slot": bool(not terminate_error),
            "terminate_error": terminate_error,
        },
    )


def _consumed_restart_request_ids(events: list[ZfEvent]) -> set[str]:
    consumed: set[str] = set()
    for event in events:
        if (event.type not in {RUN_MANAGER_RESIDENT_RESTARTED, RUN_MANAGER_RESIDENT_RESTART_FAILED,
                               RUN_MANAGER_RESIDENT_RESTART_SUPERSEDED}
                or event.origin not in {"", "kernel"} or event.actor != "run-manager-watchdog"):
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        request_id = str(payload.get("source_restart_request_id") or event.causation_id or "").strip()
        if request_id:
            consumed.add(request_id)
    return consumed


def _transport_for_role(transport: Any, instance_id: str) -> Any:
    getter = getattr(transport, "for_role", None)
    if callable(getter):
        return getter(instance_id)
    return transport


def _emit_restart_failed(
    writer: Any,
    *,
    event: ZfEvent,
    reason: str,
    extra: dict[str, Any] | None = None,
) -> None:
    payload = event.payload if isinstance(event.payload, dict) else {}
    writer.emit(
        RUN_MANAGER_RESIDENT_RESTART_FAILED,
        actor="run-manager-watchdog",
        causation_id=event.id,
        payload={
            "schema_version": "run-manager.resident-restart.v1",
            "status": "failed",
            "source_restart_request_id": event.id,
            "reason": reason,
            "instance_id": str(payload.get("instance_id") or "run-manager"),
            "tmux_session": str(payload.get("tmux_session") or ""),
            "restart_scope": "resident_only",
            "workflow_restart": False,
            **(extra or {}),
        },
    )
