import type { OnboardingBackend, OnboardingStatus } from "../../api/types";

export interface AssistantSelection {
  backend: string;
  mixedEnabled: boolean;
  verifyBackend: string;
}

export function initialAssistants(status?: OnboardingStatus | null): AssistantSelection {
  const rows = status?.backends ?? [];
  const saved = status?.primary_backend || status?.backend;
  const backend = rows.find(row => row.id === saved)?.id || rows.find(row => row.detected)?.id
    || rows.find(row => row.id === "codex")?.id || rows[0]?.id || "";
  const mixedEnabled = Boolean(status?.mixed_enabled && saved === backend);
  // Older servers persisted only a boolean for the original two-provider team.
  const legacy = backend === "claude-code" ? "codex" : backend === "codex" ? "claude-code" : "";
  return { backend, mixedEnabled, verifyBackend: mixedEnabled ? status?.verify_backend || legacy : "" };
}

export function validAssistants(selection: AssistantSelection, rows: OnboardingBackend[]) {
  const primary = rows.find(row => row.id === selection.backend);
  if (!primary) return false;
  if (!selection.mixedEnabled) return true;
  return primary.detected && rows.some(row =>
    row.detected && row.id !== primary.id && row.id === selection.verifyBackend,
  );
}
