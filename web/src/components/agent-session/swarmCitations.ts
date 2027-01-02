import type { Element, ElementContent, Root, RootContent } from "hast";
import { localDocumentLink } from "./previewRegistry";

// Normalize only a line suffix. The checkout resolver still owns the entire path.
function citation(value: string) {
  const path = value.replace(/(?:#L|:)([1-9]\d{0,7})(?:[-–]L?[1-9]\d{0,7})?$/, "#L$1");
  return localDocumentLink(path)?.ref.anchor ? path : undefined;
}

function reference(path: string, children: ElementContent[]): Element {
  return { type: "element", tagName: "a", properties: {
    href: "/#preview", "data-preview-path": path,
  }, children };
}

function inline(node: ElementContent): ElementContent[] {
  if (node.type === "text") {
    const result: ElementContent[] = [];
    let start = 0;
    const pattern = /(?<![\w.:/#?%=+\\-])([\w.\/-]+\.[a-zA-Z]+(?:#L|:)[1-9]\d{0,7}(?:[-–]L?[1-9]\d{0,7})?)(?![\w:#?/-])/g;
    for (const match of node.value.matchAll(pattern)) {
      const path = citation(match[0]);
      if (!path) continue;
      if (match.index > start) result.push({type: "text", value: node.value.slice(start, match.index)});
      result.push(reference(path, [{type: "text", value: match[0]}]));
      start = match.index + match[0].length;
    }
    if (start < node.value.length) result.push({type: "text", value: node.value.slice(start)});
    return result;
  }
  if (node.type !== "element" || node.tagName === "pre") return [node];
  if (node.tagName === "a" || node.tagName === "code") {
    const value = node.tagName === "a" ? node.properties.href
      : node.children.length === 1 && node.children[0].type === "text" ? node.children[0].value : "";
    const path = typeof value === "string" && citation(value);
    return [path ? reference(path, node.children) : node];
  }
  node.children = node.children.flatMap(inline);
  return [node];
}

/** Link text, inline code and Markdown targets after sanitization, never fenced examples. */
export function swarmCitations() {
  return (tree: Root) => {
    tree.children = tree.children.flatMap<RootContent>(node => node.type === "doctype" ? [node] : inline(node));
  };
}
