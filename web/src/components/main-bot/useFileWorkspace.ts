import { useMemo, useState, type Dispatch, type SetStateAction } from "react";
import { closeTab, openTab, updateTab, type FilePosition, type FileTabs, type FileTarget } from "./fileWorkspace";
import type { ComposerChip } from "./types";

export function useFileWorkspace(scope: string, workflow: string, show: () => void,
  setChips: Dispatch<SetStateAction<ComposerChip[]>>, onAttached: () => void) {
  const [state, set] = useState<FileTabs>({ scope, tabs: [] });
  const positions = useMemo(() => new Map<string, FilePosition>(), [scope]);
  const current: FileTabs = state.scope === scope ? state : { scope, tabs: [] };
  if (state.scope !== scope) set(current);
  function open(target: FileTarget, pinned = false) {
    set(prev => openTab(prev, target, pinned));
    show();
  }
  function attach(chip: ComposerChip) {
    setChips(prev => prev.some(c => c.id === chip.id && c.fileScope === scope) ? prev :
      [...prev, { ...chip, fileScope: scope, attachmentScope: workflow }]);
    onAttached();
  }
  return {
    ...current, open, positions,
    select: (active: string) => set(prev => ({ ...prev, active })),
    close: (id: string) => set(prev => closeTab(prev, id)),
    update: (id: string, change: Parameters<typeof updateTab>[2]) => set(prev => updateTab(prev, id, change)),
    attachFile: (path: string) => attach({
      id: "file:" + path, kind: "file", label: path.split("/").pop() || path, detail: path, value: path,
    }),
    quote: ({ label, value }: { label: string; value: string }) => attach({
      id: "file-quote:" + Date.now(), kind: "quote", label, value, detail: value.slice(0, 320),
    }),
  };
}
export type FileWorkspace = ReturnType<typeof useFileWorkspace>;
