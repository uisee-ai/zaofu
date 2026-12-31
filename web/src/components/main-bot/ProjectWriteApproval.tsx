import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, FileCode2, FilePlus2, LoaderCircle, ShieldCheck, X } from "lucide-react";
import { readMainBotFile } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import "./ProjectWriteApproval.css";

interface WriteInput {
  path: string;
  content: string;
  before_sha256: string;
  sha256: string;
}

const digestPattern = /^[a-f0-9]{64}$/;

// Only describe the exact single-file tool contract. Keep other inputs visible in the generic card.
export function projectWriteInput(req: Record<string, unknown>): WriteInput | null {
  if (req.origin !== "provider_tool" || req.tool !== "project_write" || req.team_member ||
      req.team_branch || req.session_allowed !== false) return null;
  const raw = req.input;
  if (!raw || typeof raw !== "object" || Array.isArray(raw) || Object.keys(raw).length !== 4) return null;
  const { path, content, before_sha256, sha256 } = raw as Partial<WriteInput>;
  if (typeof path !== "string" || path.length > 512 || /[\\\p{C}]/u.test(path) ||
      path.split("/").some(part => !part || part.startsWith(".") || part.trim() !== part) ||
      typeof content !== "string" || content.length > 32768 ||
      typeof before_sha256 !== "string" || (before_sha256 !== "new" && !digestPattern.test(before_sha256)) ||
      typeof sha256 !== "string" || !digestPattern.test(sha256)) return null;
  return { path, content, before_sha256, sha256 };
}

async function matchesDigest(content: string, digest: string): Promise<boolean | null> {
  try {
    const buffer = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(content));
    return Array.from(new Uint8Array(buffer), n => n.toString(16).padStart(2, "0")).join("") === digest;
  } catch {
    return null;
  }
}

// Show the complete files and highlight the span between the unchanged prefix and suffix.
function compare(before: string, after: string) {
  const oldLines = before.match(/[^\n]*\n|[^\n]+$/g) ?? [];
  const newLines = after.match(/[^\n]*\n|[^\n]+$/g) ?? [];
  const limit = Math.min(oldLines.length, newLines.length);
  let first = 0;
  let last = 0;
  while (first < limit && oldLines[first] === newLines[first]) first++;
  while (last < limit - first && oldLines.at(-1 - last) === newLines.at(-1 - last)) last++;
  return [oldLines, newLines].map(lines => (
    <pre className="mono" dir="ltr">
      {lines.slice(0, first).join("")}
      <mark>{lines.slice(first, lines.length - last).join("")}</mark>
      {lines.slice(lines.length - last).join("")}
    </pre>
  ));
}

async function originalText(projectId: string, input: WriteInput): Promise<string | null> {
  if (input.before_sha256 === "new") return null;
  try {
    const file = await readMainBotFile(projectId, input.path);
    if (file.path === input.path && file.truncated === false && typeof file.content === "string"
        && await matchesDigest(file.content, input.before_sha256)) return file.content;
  } catch {
    // An unavailable or changed file must not be shown as the reviewed base.
  }
  return null;
}

function FileReview({ input, original, backend, onClose }: {
  input: WriteInput;
  original: Promise<string | null>;
  backend: string;
  onClose: () => void;
}) {
  const { t } = useUiPreferences();
  const dialog = useRef<HTMLDialogElement>(null);
  const [before, setBefore] = useState<string | null>();
  const { path, content, before_sha256, sha256 } = input;
  const create = before_sha256 === "new";
  useEffect(() => {
    dialog.current?.showModal();
    void original.then(setBefore);
  }, [original]);
  const [oldText, newText] = before == null ? [] : compare(before, content);
  return (
    <dialog ref={dialog} className="mb-write-review" aria-label={path} onClose={onClose}>
      <header>
        <FileCode2 size={18} /><strong className="mono"><bdi>{path}</bdi></strong>
        <button type="button" className="mb-btn-ghost" onClick={() => dialog.current?.close()}>
          <X size={14} />{t("Close")}
        </button>
      </header>
      <div className="mb-write-scroll">
        {!create && before === null && <p role="alert">{t("Could not verify the original file. Only the proposed text is shown.")}</p>}
        {!create && before === undefined && <p role="status">{t("Checking the original file…")}</p>}
        <div className="mb-write-versions">
          {oldText && <section><strong>{t("Before replacement")}</strong>{oldText}</section>}
          <section>
            <strong>{t("Proposed content")}</strong>
            {newText ?? <pre className="mono" dir="ltr">{content}</pre>}
          </section>
        </div>
        <details>
          <summary>{t("Technical details")}</summary>
          <div className="mono">{[backend, "project_write"].filter(Boolean).join(" · ")}</div>
          {!create && <div className="mono">{t("Before replacement")} · SHA-256 {before_sha256}</div>}
          <div className="mono">{t("Proposed content")} · SHA-256 {sha256}</div>
        </details>
      </div>
    </dialog>
  );
}

export function ProjectWriteApproval({ input, projectId, workspace, backend, busy, error, onDecision }: {
  input: WriteInput;
  projectId: string;
  workspace: string;
  backend: string;
  busy: boolean;
  error: string;
  onDecision: (decision: "allow_once" | "decline", words?: string) => Promise<void>;
}) {
  const { t } = useUiPreferences();
  const [review, setReview] = useState<Promise<string | null>>();
  const [declining, setDeclining] = useState(false);
  const [verified, setVerified] = useState<boolean | null>();
  const { content, path, before_sha256, sha256 } = input;
  const create = before_sha256 === "new";
  useEffect(() => {
    let active = true;
    setVerified(undefined);
    void matchesDigest(content, sha256).then(ok => { if (active) setVerified(ok); });
    return () => { active = false; };
  }, [content, sha256]);

  const html = /\.html$/i.test(path);
  const test = /(?:^|[./_-])(?:spec|test)\.[^.]+$/i.test(path);
  const kind = html ? t("Web page") : test ? t("Automated test") : t("Project file");
  const question = !create ? t("Allow the main agent to overwrite a file?")
    : html ? t("Allow the main agent to create a web page?")
    : test ? t("Allow the main agent to add a test file?")
    : t("Allow the main agent to create a file?");
  const choice = declining ? t("You chose to decline")
    : create ? t("You chose to allow creation") : t("You chose to allow overwrite");
  // Treat the title as an untrusted excerpt, never as markup or instructions.
  const title = html && verified && content.slice(0, 4096).match(/<title\s*>([^<>]{1,80})<\/title\s*>/i)?.[1]
    .replace(/\p{Cf}/gu, "").replace(/\s+/g, " ").trim();
  const lines = content.split("\n").length - Number(!content || content.endsWith("\n"));
  const bytes = new TextEncoder().encode(content).byteLength;
  const size = bytes >= 1024 ? (bytes / 1024).toFixed(1) + " KB" : bytes + " B";
  const submit = (decline: boolean, words?: string) => {
    if (busy) return;
    setDeclining(decline);
    if (decline) void onDecision("decline", words);
    else void onDecision("allow_once");
  };
  return (
    <div className="mb-write" data-testid="mb-project-write">
      <div className="mb-write-head">
        {create ? <FilePlus2 size={18} /> : <AlertTriangle size={18} />}
        <strong>{busy ? choice : question}</strong>
        <span role="status">
          {busy ? <><LoaderCircle className="mb-spin" size={15} />
            {declining ? t("Submitting decline…") : t("Submitting approval…")}</>
            : <><ShieldCheck size={15} />{t("One-time access to this file only")}</>}
        </span>
      </div>
      <div className="mb-write-file">
        <div>
          <div className="mb-write-name">
            <span>{t("Project")} <bdi>{workspace}</bdi></span>
            <strong className="mono"><bdi>{path}</bdi></strong>
          </div>
          <div className="mb-write-meta">
            {title ? <>{t("Page title")} <bdi>“{title}”</bdi></> : kind}
            {verified !== false && <> · {t("{count} lines").replace("{count}", String(lines))} · {size}</>}
          </div>
        </div>
        <button type="button" className="mb-btn-ghost" onClick={() => setReview(originalText(projectId, input))} aria-haspopup="dialog">
          <FileCode2 size={15} />{create ? t("View contents") : t("Compare changes")}
        </button>
      </div>
      <div>
        {create && path.startsWith("docs/") && path.endsWith(".md") &&
          <span>{t("Approval also creates any missing folders for this document.")} </span>}
        {!create && <strong className="mb-write-warning">{content
          ? t("This will replace the entire file.") : t("This will erase all content in the file.")} </strong>}
        {html && verified && /<script[\s>]/i.test(content)
          ? t("Saving does not run code. Opening this page may run its scripts.")
          : t("Saving does not run code. Further writes require approval.")}
      </div>
      {verified === false && <div role="alert">{t("The preview differs from the proposed file. Decline and request a new preview.")}</div>}
      {verified === null && <div role="alert">{t("This browser could not verify the file preview.")}</div>}
      {error && <div role="alert">{t("Could not submit your decision. Check that the request is still current.")} {error}</div>}
      <FileDecisionActions busy={busy} canApprove={verified !== undefined && verified !== false}
        label={create ? t("Allow creation") : t("Allow overwrite")} destructive={!create} submit={submit} />
      {review && <FileReview input={input} backend={backend} original={review} onClose={() => setReview(undefined)} />}
    </div>
  );
}

export function FileDecisionActions({ busy, canApprove, label, destructive, submit }: {
  busy: boolean;
  canApprove: boolean;
  label: string;
  destructive?: boolean;
  submit: (decline: boolean, words?: string) => void;
}) {
  const { t } = useUiPreferences();
  const [words, setWords] = useState("");
  return (
    <div className="mb-write-actions">
      <input type="text" className="mb-inline-input" data-testid="mb-decline-words-input"
        placeholder={t("Instructions if declining (optional)")} aria-label={t("Instructions if declining (optional)")}
        disabled={busy} value={words} onChange={event => setWords(event.target.value)}
        onKeyDown={event => {
          if (event.key === "Enter" && !event.nativeEvent.isComposing) {
            event.preventDefault();
            submit(true, words);
          }
        }} />
      <button type="button" className="mb-btn-ghost" data-testid="mb-decline-btn"
        disabled={busy} onClick={() => submit(true, words)}>{t("Decline")}</button>
      <button type="button" className={destructive ? "mb-btn-danger-ghost" : "mb-btn-primary"}
        data-testid="mb-approve-once-btn" disabled={busy || !canApprove}
        onClick={() => submit(false)}>
        <Check size={15} />{label}
      </button>
    </div>
  );
}
