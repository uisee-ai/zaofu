import { MarkdownText } from "../agent-session/MarkdownText";
import { useTeamText } from "../main-bot/useAgentTeam";
import type { Board } from "./SwarmBoard";

type RecordRow = NonNullable<Board["review_history"]>[number];

export function SwarmEvidenceSummary({board}: {board: Board}) {
  const l = useTeamText();
  const records = new Map<string, RecordRow>();
  for (const row of board.review_history ?? []) {
    if (row.artifact_ref && /^sha256:[a-f0-9]{64}$/i.test(row.digest ?? "") && !row.superseded) {
      records.set(row.artifact_ref, row);
    }
  }
  const cited = new Map<string, {row: RecordRow; label: string}>();
  // Only replace links with matching board evidence. Keep the handoff source
  // intact and let the standard Markdown policy handle every other URL.
  const text = board.summary.replace(
    /(?<!!)\[([^\[\]\n]+)\]\((artifact:\/\/artifact-version-[a-zA-Z0-9_-]+)\)/g,
    (link: string, label: string, ref: string) => {
      const row = records.get(ref);
      if (!row) return link;
      cited.set(ref, {row, label});
      return label + " (`#" + row.number + "`)";
    },
  );
  return <>
    <MarkdownText content={text} />
    {Array.from(cited, ([ref, {row, label}]) => {
      const post = board.posts.find(p => p.number === row.number && p.evidence?.artifact_ref === ref);
      return <details className="zs-citation" data-testid="swarm-evidence" key={ref}>
        <summary>#{row.number} · {label}</summary>
        <dl>
          {row.check_status && <><dt>{l("验证结果", "Check")}</dt>
            <dd>{row.check_status === "passed" ? l("通过", "Passed")
              : row.check_status === "failed" ? l("失败", "Failed") : row.check_status}</dd></>}
          {row.tree && <><dt>{l("代码树", "Tree")}</dt><dd><code>{row.tree}</code></dd></>}
          <dt>{l("产物摘要", "Digest")}</dt><dd><code>{row.digest}</code></dd>
        </dl>
        {post?.evidence?.excerpt && <pre>{post.evidence.excerpt}</pre>}
        <label>{l("证据引用", "Evidence reference")} #{row.number}
          <input readOnly value={ref} onFocus={event => event.currentTarget.select()} />
        </label>
      </details>;
    })}
  </>;
}
