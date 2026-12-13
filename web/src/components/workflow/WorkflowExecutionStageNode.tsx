import { useUiPreferences } from "../../app/UiPreferences";
import { formatDateTime } from "../../lib/uiPreferences.js";
import { WorkflowTeamRoster } from './WorkflowTeamRoster';
import { useState } from 'react';
import { Handle, Position, type Node, type NodeProps } from '@xyflow/react';
import { statusLabels, workflowNodeLabel, type SdlcNode } from './sdlcGraphModel';
import { observedWorkers, stageWorkers, workerActivity } from './executionGraphModel';

type StageNode = Node<{ node: SdlcNode; allNodes: SdlcNode[]; partial: boolean; operationIds?: string[]; mode: 'aggregate' | 'records'; onSelect: (id: string) => void }, 'executionStage'>;

export function WorkflowExecutionStageNode({ data }: NodeProps<StageNode>) {
  const { language } = useUiPreferences();
  const zh = language === "zh-CN";
  const label = (status: string) => zh ? statusLabels[status] || status : status.replaceAll("_", " ");
  const [expanded, setExpanded] = useState(false);
  const { node, allNodes, partial, onSelect, mode } = data;
  const stageId = String(node.data.stage_id || node.id.replace('workflow:stage:', ''));
  const roleNode = node.id.startsWith('workflow:role:');
  const unassigned = Boolean(node.data.unassigned_execution);
  const workers = roleNode || unassigned ? observedWorkers(allNodes.filter(item => data.operationIds?.includes(item.id))) : stageWorkers(allNodes, stageId);
  const roles = new Set(workers.map(worker => worker.role)).size;
  const records = workers.reduce((sum, worker) => sum + worker.records.length, 0);
  const items = mode === 'records' ? workers.flatMap(worker => worker.records.map(record => ({ ...worker, latest: record, records: [record] }))) : workers;
  const visible = expanded ? items : items.slice(0, 2);
  return <div className="execution-graph-stage">
    <Handle type="target" position={Position.Left} />
    <header><div><small>{roleNode ? (zh ? '角色执行' : 'Role') : unassigned ? (zh ? '执行归属' : 'Attribution') : (zh ? '阶段' : 'Stage')}</small><strong title={node.label}>{workflowNodeLabel(node)}</strong></div><span>{roleNode || unassigned ? (zh ? '已观测' : 'Observed') : label(node.status)}</span></header>
    <WorkflowTeamRoster node={node} />
    <p className="execution-graph-count">{partial ? (zh ? '执行记录未加载' : 'Records not loaded') : zh ? `${roles} 个已观测角色 · ${records} 条执行记录` : `Roles observed · ${roles} / Records · ${records}`}</p>
    <div className={`execution-graph-worker-list${expanded ? ' is-expanded nowheel' : ''}`}>{visible.map(worker => {
      const activity = workerActivity(worker.latest);
      const displayTime = formatDateTime(activity?.time);
      const task = worker.taskId ? allNodes.find(item => item.kind === 'task' && String(item.data.task_id || '') === worker.taskId) : undefined;
      return <button className="execution-graph-worker nodrag" type="button" key={mode === 'records' ? worker.latest.id : JSON.stringify([worker.role, worker.taskId])} onClick={event => { event.stopPropagation(); onSelect(worker.latest.id); }}>
        <span className="execution-worker-heading"><b>{worker.role}</b><em>{zh ? '最近观测' : 'Last observed'} · {label(worker.latest.status)}</em></span>
        <span title={task?.label || worker.taskId}>{zh ? '任务' : 'Task'} · {task ? `${worker.taskId} · ${task.label}` : worker.taskId || (zh ? '未关联' : 'Unassigned')}</span>
        <span title={activity?.time || ''}>{zh ? '最近活动' : 'Latest activity'} · {activity ? `${activity.label}${activity.time ? ` · ${displayTime}` : ''}` : (zh ? '活动未观测' : 'No observations')}</span>
        {mode === 'aggregate' && worker.records.length > 1 && <span>{worker.records.length} {zh ? '条执行记录' : 'records'}</span>}
        {mode === 'records' && <span title={worker.latest.id}>{zh ? '记录' : 'Record'} · {String(worker.latest.data.active_attempt_id || worker.latest.id)}</span>}
      </button>;
    })}</div>
    {!partial && !workers.length && <p className="execution-graph-empty">{zh ? '尚未观测到工作实例执行' : 'No worker activity observed'}</p>}
    {items.length > 2 && <button className="execution-graph-more nodrag" type="button" aria-expanded={expanded} onClick={event => { event.stopPropagation(); setExpanded(!expanded); }}>{expanded ? (zh ? '收起' : 'Collapse') : zh ? `展开全部 ${items.length} ${mode === 'records' ? '条执行记录' : '组角色 / 任务'}` : `Show all (${items.length})`}</button>}
    <Handle type="source" position={Position.Right} />
  </div>;
}
