import { useState } from "react";
import { FolderLock } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { useTeamText } from "./useAgentTeam";

export function DirectoryAccess({ projectId, threadId, root }: {
  projectId: string; threadId: string; root?: string;
}) {
  const l = useTeamText();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  async function revoke() {
    setBusy(true);
    try {
      const { revoked } = await mbFetch<{ revoked: number }>(projectId,
        `/threads/${encodeURIComponent(threadId)}/revoke-directories`, { method: "POST" });
      setNotice(revoked ? l("已撤销，后续访问需重新授权。", "Future reads require approval.")
        : l("本对话没有额外授权。", "No additional grants for this chat."));
    } catch {
      setNotice(l("撤销失败，请重试。", "Unable to revoke. Try again."));
    } finally { setBusy(false); }
  }
  return <div className="mb-directory-scope" data-testid="mb-directory-scope">
    <strong><FolderLock size={14}/>{l("仅限当前项目", "Current project only")}</strong>
    {root && <bdi className="mono" title={root}>{root}</bdi>}
    <span>{l("完全访问也限于此目录。需要读取其他目录时，在消息中指定绝对路径并单独批准。", "Full Access stays here. To read another directory, name its absolute path in chat and approve the request.")}</span>
    <button type="button" disabled={busy} onClick={() => void revoke()}>
      {l("撤销本对话的目录授权", "Revoke directory grants for this chat")}
    </button>
    {notice && <span role="status">{notice}</span>}
  </div>;
}
