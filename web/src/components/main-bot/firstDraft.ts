// Pass the new project's unsent prompt to its first composer without touching any other thread.
let pending: { project: string; text: string } | undefined;

export function prepareFirstDraft(project: string, text: string) {
  pending = { project, text };
}

export function takeFirstDraft(project: string, thread: string) {
  if (pending?.project !== project || thread !== "kanban:" + project) return "";
  const { text } = pending;
  pending = undefined;
  return text;
}
