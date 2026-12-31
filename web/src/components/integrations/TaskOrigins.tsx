import type { Task, TaskDetail } from "../../api/types";
import { useIntegrations, useTr } from "./api";
import { taskOrigins } from "./workItemsModel";

export default function TaskOrigins({
  project,
  task,
  detail,
  allowed,
}: {
  project: string;
  task: Task;
  detail: TaskDetail | null;
  allowed: boolean;
}) {
  const t = useTr();
  const { data } = useIntegrations(project, allowed);
  const contract = detail?.contract ?? task.contract;
  const issues = taskOrigins(data?.items ?? [], { ...task, contract });
  const goals = new Set<string>();
  for (const { link } of issues) {
    const previous = link.history?.filter((h) => h.task_ids?.includes(task.id) || h.task_id === task.id) ?? [];
    for (const entry of previous) if (entry.feature_id) goals.add(entry.feature_id);
    if (link.feature_id && (!previous.length || link.task_ids?.includes(task.id))) goals.add(link.feature_id);
  }
  if (typeof contract?.feature_id === "string" && contract.feature_id) goals.add(contract.feature_id);
  if (!issues.length && !goals.size) return null;
  const url = (page: string, work: string) => "?" + new URLSearchParams({ project, page, work });
  return (
    <nav className="ix ix-row" aria-label={t("来源工作项", "Source work items")}>
      {issues.map(({ key, qualified }) => (
        <a key={key} href={url("issues", "issue:" + key)}>
          {qualified}
        </a>
      ))}
      {[...goals].map((id) => (
        <a key={id} href={url("features", "goal:" + id)}>
          {t("功能", "Feature")} · {id}
        </a>
      ))}
    </nav>
  );
}
