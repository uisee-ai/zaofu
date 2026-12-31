import { ReplyFiles } from "../main-bot/TurnDiffSummary";
import { MarkdownText } from "../agent-session/MarkdownText";
import { useTeamText } from "../main-bot/useAgentTeam";
import type { Board } from "./SwarmBoard";

type RecordRow = NonNullable<Board["review_history"]>[number];

function boardEvidence(board: Board) {
  // Select the latest attempt before filtering. A failed or incomplete retry
  // must never revive a previous pass, even if both remain in review history.
  const latest = new Map<string, RecordRow>();
  const history = new Map<string, RecordRow>();
  for (const row of board.review_history ?? []) {
    const key = row.stage === "team_verify" ? "team"
      : row.stage === "verify" && row.owner ? "worker:" + row.owner : "";
    if (!key) continue;
    if ((latest.get(key)?.number ?? 0) < row.number) latest.set(key, row);
    if (row.artifact_ref && /^artifact:\/\/artifact-version-[a-zA-Z0-9_-]+$/.test(row.artifact_ref)
        && /^sha256:[a-f0-9]{64}$/i.test(row.digest ?? "")
        && (row.check_status === "passed" || row.check_status === "failed")) {
      history.set(row.artifact_ref, row);
    }
  }
  const records = new Map<string, RecordRow>();
  const attempts = [...latest.values()].sort((a, b) => a.number - b.number);
  for (const row of attempts) {
    const ref = row.artifact_ref;
    if (row.superseded || row.check_status !== "passed" || row.verdict !== "pass"
        || (row.state && row.state !== "answered") || !ref || history.get(ref) !== row) continue;
    if (row.stage === "verify" && row.owner) {
      if (board.verified && (!row.version || board.verified[row.owner] !== row.version)) continue;
      if (board.final_review && (!row.version || board.final_review.versions[row.owner] !== row.version)) continue;
    } else if (row !== attempts.at(-1)) continue;
    records.set(ref, row);
  }
  return {records, history};
}

export function SwarmMarkdown({content}: {content: string}) {
  return <ReplyFiles><MarkdownText className="swarm-markdown" content={content} /></ReplyFiles>;
}

export function SwarmEvidenceSummary({board}: {board: Board}) {
  const l = useTeamText();
  const {records, history} = boardEvidence(board);
  const labels = new Map<string, string>();
  // Keep the original handoff intact. Only shorten complete, local references.
  const text = board.summary.replace(
    /(?<!!)\[([^\[\]\n]+)\]\((artifact:\/\/artifact-version-[a-zA-Z0-9_-]+)\)|(?<!`)`(artifact:\/\/artifact-version-[a-zA-Z0-9_-]+)`(?!`)|(?<![\w`/=?#(])(artifact:\/\/artifact-version-[a-zA-Z0-9_-]+)(?![\w\-/?#])/g,
    (link: string, label?: string, url?: string, code?: string, bare?: string) => {
      const ref = url ?? code ?? bare ?? "";
      const row = records.get(ref);
      if (!row) {
        const old = history.get(ref);
        if (!old) return link;
        const note = "`#" + old.number + " · " + l("历史记录", "Historical") + "`";
        return label ? label + " (" + note + ")" : note;
      }
      if (label) labels.set(ref, label);
      return label ? label + " (`#" + row.number + "`)" : "`#" + row.number + "`";
    },
  );
  return <>
    <SwarmMarkdown content={text} />
    {Array.from(records, ([ref, row]) => {
      const label = labels.get(ref) ?? (row.stage === "team_verify"
        ? l("组合测试", "Combined test") : l("独立测试", "Independent test"));
      const post = board.posts.find(p => p.number === row.number && p.evidence?.artifact_ref === ref);
      return <details className="zs-citation" data-testid="swarm-evidence" key={ref}>
        <summary>#{row.number} · {label}</summary>
        <dl>
          <dt>{l("验证结果", "Check")}</dt><dd>{l("通过", "Passed")}</dd>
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
