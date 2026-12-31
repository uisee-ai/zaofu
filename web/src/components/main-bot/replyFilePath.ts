/** Resolve a Markdown file reference only within the selected checkout.
 * File reads and turn-version checks remain authoritative on the server. */
export function replyFilePath(ref: string, root?: string): string | undefined {
  if (!root || !ref) return;
  let path: string;
  try { path = decodeURIComponent(ref); } catch { return; }
  if (/[\\?#\x00-\x1f]|^[a-z][a-z+.-]*:/i.test(path)) return;
  const prefix = root.replace(/\/+$/, "") + "/";
  if (path.startsWith("/")) {
    if (!path.startsWith(prefix)) return;
    path = path.slice(prefix.length);
  } else if (path.startsWith("./")) path = path.slice(2);
  if (path.split("/").some(part => !part || part.startsWith("."))) return;
  return path;
}
