import type { RootContent } from "hast";
import { common, createLowlight } from "lowlight";

const colors = createLowlight(common);
const aliases: Record<string, string> = {
  tsx: "typescript", jsx: "javascript", cjs: "javascript", mjs: "javascript",
  htm: "xml", html: "xml", svg: "xml", vue: "xml", sh: "bash", toml: "ini", h: "cpp",
};

export interface Token { text: string; style: string }

// Preserve multi-line comments and strings. Render only text and token classes in React.
export function highlight(path: string, source: string) {
  const ext = path.split(".").pop()!.toLowerCase();
  const lang = aliases[ext] || ext;
  if (!colors.registered(lang) || source.length > 120_000 || source.split("\n").some(s => s.length > 5000)) return;
  const lines: Token[][] = [[]];
  function visit(nodes: RootContent[], style: string) {
    for (const node of nodes) {
      if (node.type === "element") {
        const names = node.properties.className;
        visit(node.children, Array.isArray(names) ? names.join(" ") : style);
      } else if (node.type === "text") {
        node.value.split("\n").forEach((text, i) => {
          if (i) lines.push([]);
          if (text) lines[lines.length - 1].push({ text, style });
        });
      }
    }
  }
  visit(colors.highlight(lang, source).children, "");
  return lines;
}
