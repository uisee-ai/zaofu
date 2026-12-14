// Only check authored labels. Data from the user and from providers is opaque.
import { readFileSync, readdirSync } from "node:fs";
import ts from "typescript";

const keys = new Set();
const issues = [];
const slots = text => (text.match(/\{\w+\}/g) ?? []).sort().join(",");
const entryFiles = /^components\/workspace\/(WelcomeWizard|ProjectAdmissionModal|ProjectInitOnboarding|WorkspaceRail)\.tsx$/;
const fixedNames = new Set(["ZaoFu", "Z", "Python", "Node.js", "Go", "Rust"]);
function checkEntryCopy(node, file) {
  let copy;
  if (ts.isJsxText(node)) copy = node.text.trim();
  if (ts.isJsxAttribute(node) && ["aria-label", "title", "placeholder"].includes(node.name.text)
      && node.initializer && ts.isStringLiteral(node.initializer)) copy = node.initializer.text;
  if (copy && /[a-z\p{Script=Han}]/iu.test(copy) && !fixedNames.has(copy)) {
    issues.push(`${file}: untranslated interface text "${copy}"`);
  }
}
function walk(file, check) {
  const tree = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
  function visit(node) {
    check(node, file);
    ts.forEachChild(node, visit);
  }
  visit(tree);
}

for (const file of ["src/lib/uiMessages.ts", "src/lib/workspaceMessages.ts"]) {
  walk(file, node => {
    if (!ts.isPropertyAssignment(node)) return;
    const key = node.name.text;
    if (keys.has(key)) issues.push(`${file}: duplicate key ${key}`);
    if (!ts.isStringLiteral(node.initializer) || !node.initializer.text.trim()) issues.push(`${file}: empty translation for ${key}`);
    if (ts.isStringLiteral(node.initializer) && slots(key) !== slots(node.initializer.text)) {
      issues.push(`${file}: inconsistent placeholders for "${key}"`);
    }
    keys.add(key);
  });
}
walk("src/lib/studioMessages.ts", node => {
  if (!ts.isPropertyAssignment(node)) return;
  if (!ts.isArrayLiteralExpression(node.initializer) || node.initializer.elements.length !== 2
      || node.initializer.elements.some(item => !ts.isStringLiteral(item) || !item.text.trim())) {
    issues.push(`Incomplete language pair for ${node.name.text}`);
  }
});
for (const file of readdirSync("src", { recursive: true })) {
  if (!file.endsWith(".tsx") && file !== "components/workspace/projectEntryText.ts") continue;
  walk("src/" + file, node => {
    if (entryFiles.test(file)) checkEntryCopy(node, file);
    if (!ts.isCallExpression(node) || !ts.isIdentifier(node.expression)
      || !["t", "uiText"].includes(node.expression.text) || node.arguments.length !== 1) return;
    function check(value) {
      if (ts.isConditionalExpression(value)) {
        check(value.whenTrue);
        check(value.whenFalse);
      } else if (ts.isStringLiteralLike(value) && /[a-z]/i.test(value.text) && !keys.has(value.text)) {
        issues.push(`${file}: missing translation for "${value.text}"`);
      }
    }
    check(node.arguments[0]);
  });
}
if (issues.length) {
  console.error([...new Set(issues)].join("\n"));
  process.exitCode = 1;
} else {
  console.log(`Checked ${keys.size} labels and all studio language pairs.`);
}
