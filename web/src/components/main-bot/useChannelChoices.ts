import { useEffect, useState } from "react";
import { getChannels } from "../../api/client";
import type { ChannelSummary } from "../../api/types";

function topics(row?: ChannelSummary): string[] {
  const names = new Set<string>(Object.keys(row?.discussions || {}));
  if (Array.isArray(row?.threads)) {
    for (const entry of row.threads) if (entry?.thread_id) names.add(entry.thread_id);
  }
  return names.size ? Array.from(names) : ["main"];
}

export function useChannelChoices(project:string, open:boolean, channel:string) {
  const [channels, setChannels] = useState<ChannelSummary[]>();
  const [error, fail] = useState("");
  useEffect(() => {
    if (!open) { setChannels(undefined); return; }
    let live = true;
    fail("");
    getChannels(project, true).then(data => {
      if (live) setChannels(data.channels.filter(row => row.status === "open"));
    }).catch(e => { if (live) fail(String(e)); });
    return () => { live = false; };
  }, [open, project]);
  return { channels:channels ?? [], loaded:!!channels, error, choices: topics(channels?.find(c=>c.channel_id===channel)) };
}
