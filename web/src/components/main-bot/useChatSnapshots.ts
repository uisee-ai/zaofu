import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { listMainBotCheckpoints, type MainBotCheckpoint } from "../../api/mainBotClient";
import type { MainBotRenderedTurn } from "./types";

type Target = { prompt?: string; checkpoint: MainBotCheckpoint | null };

export function useChatSnapshots(projectId: string, threadId: string, checkoutId?: string) {
  const [rows, setRows] = useState<MainBotCheckpoint[]>([]);
  const [rewindTarget, setRewindTarget] = useState<Target | null>(null);
  const latest = useRef(0);
  const loadCheckpoints = useCallback(async () => {
    const id = ++latest.current;
    if (!projectId || !threadId) return;
    try {
      const result = await listMainBotCheckpoints(projectId, threadId);
      if (id === latest.current) setRows(result.checkpoints || []);
    } catch {
      if (id === latest.current) setRows([]);
    }
  }, [projectId, threadId]);

  useEffect(() => {
    setRows([]);
    void loadCheckpoints();
    return () => { latest.current++; };
  }, [loadCheckpoints]);
  useEffect(() => { setRewindTarget(null); }, [projectId, threadId, checkoutId]);

  const checkpoints = useMemo(() => rows.filter(c => c.project_id === projectId && c.thread_id === threadId
    && (!c.checkout_id || c.checkout_id === checkoutId)), [rows, projectId, threadId, checkoutId]);
  function editFromHere(turn: MainBotRenderedTurn) {
    // A resumed turn can have multiple snapshots. Rewind to the first attempt of this exact message.
    const checkpoint = [...checkpoints].reverse().find(c => turn.messageId && c.message_id
      ? c.message_id === turn.messageId
      : (turn.checkpointId && c.checkpoint_id === turn.checkpointId) || (turn.turnId && c.turn_id === turn.turnId));
    setRewindTarget({ prompt: turn.content, checkpoint: checkpoint ?? null });
  }

  return { checkpoints, loadCheckpoints, editFromHere, rewindTarget, setRewindTarget };
}
