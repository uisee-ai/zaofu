interface EditInput {
  path: string;
  before_sha256: string;
  sha256: string;
  start_line: number;
  before: string;
  after: string;
}

const sourceFile = /\.(?:py|[cm]?js|jsx|tsx?|css|html|go|rs|java|c|cpp|h|vue|svelte)$/i;
const digest = /^[a-f0-9]{64}$/;
const utf8 = new TextEncoder();

function reviewable(text: unknown): text is string {
  return typeof text === "string" && text.length <= 8192 &&
    !/[\p{C}\p{Z}]/u.test(text.replace(/\r\n|[\n\t \u3000]/g, ""));
}

// The hashes identify whole files. The host verifies them against the checkout at apply time.
export function projectEditInput(req: Record<string, unknown>): EditInput | null {
  if (req.origin !== "provider_tool" || req.tool !== "project_edit" || req.team_member ||
      req.team_branch || req.session_allowed !== false) return null;
  const raw = req.input;
  if (!raw || typeof raw !== "object" || Array.isArray(raw) || Object.keys(raw).length !== 6) return null;
  const { path, before_sha256, sha256, start_line, before, after } = raw as Partial<EditInput>;
  if (typeof path !== "string" || utf8.encode(path).length > 512 || !sourceFile.test(path) ||
      /[\\\p{C}\p{Z}]/u.test(path.replaceAll(" ", "")) ||
      path.split("/").some(part => !part || part.startsWith(".") || part.trim() !== part) ||
      typeof before_sha256 !== "string" || !digest.test(before_sha256) ||
      typeof sha256 !== "string" || !digest.test(sha256) || sha256 === before_sha256 ||
      typeof start_line !== "number" || !Number.isSafeInteger(start_line) || start_line < 1 || start_line > 32769 ||
      !reviewable(before) || !reviewable(after) || before === after ||
      utf8.encode(before + after).length > 8192 ||
      changedLines(before, start_line).length + changedLines(after, start_line).length > 80) return null;
  return { path, before_sha256, sha256, start_line, before, after };
}

export function changedLines(text: string, startLine: number) {
  const rows = text.match(/[^\n]*\n|[^\n]+$/g) ?? [];
  return rows.map((row, index) => ({
    number: startLine + index,
    content: row.replace(/\r?\n$/, ""),
    ending: row.endsWith("\r\n") ? "CRLF" : row.endsWith("\n") ? "LF" : "",
  }));
}
