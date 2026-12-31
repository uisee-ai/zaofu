import { deepStrictEqual, strictEqual } from "node:assert";
import { changedLines, projectEditInput } from "../src/components/main-bot/projectEdit.js";

const input = {
  path: "app/server.mjs", before_sha256: "a".repeat(64), sha256: "b".repeat(64),
  start_line: 12, before: "\treturn 1;  \r\n\n", after: "\treturn 2;",
};
const request = { origin: "provider_tool", tool: "project_edit", session_allowed: false, input };
const parse = (overrides: Record<string, unknown>) => projectEditInput({ ...request, input: { ...input, ...overrides } });
deepStrictEqual(projectEditInput(request), input);
deepStrictEqual(changedLines(input.before, 12), [
  { number: 12, content: "\treturn 1;  ", ending: "CRLF" },
  { number: 13, content: "", ending: "LF" },
]);
deepStrictEqual(changedLines(input.after, 12), [{ number: 12, content: "\treturn 2;", ending: "" }]);
deepStrictEqual(changedLines("", 12), []);
for (const delta of [
  { before: "待\u3000审批", after: "已\u3000批准" },
  { before: "" }, { after: "" }, { before: "\n".repeat(79), after: "\n" },
  { before: "", after: "🙂".repeat(2048) },
]) deepStrictEqual(parse(delta), { ...input, ...delta });

for (const delta of [
  { origin: "user" }, { tool: "project_write" }, { team_member: "other" }, { team_branch: "feature" },
  { session_allowed: true }, { session_allowed: undefined }, { input: null }, { input: [] },
]) strictEqual(projectEditInput({ ...request, ...delta }), null);

for (const delta of [
  { before: "a\u2028b" }, { after: "x\u2067" }, { path: "a\u3000b.js" },
  { path: "../server.mjs" }, { path: "/absolute.js" }, { path: ".hidden/app.js" }, { path: "bad\\app.js" },
  { path: "中".repeat(171) + ".py" }, { after: "\u200b" },
  { path: "settings.yaml" }, { before_sha256: "new" }, { sha256: "abc" }, { sha256: input.before_sha256 },
  { unknown: "more" }, { before: null }, { after: input.before }, { after: undefined }, { start_line: "12" },
  { start_line: 0 }, { start_line: 2.5 }, { start_line: 32770 }, { before: "a\rb" }, { after: "\u202e" },
  { before: "\n".repeat(80), after: "a" }, { before: "a", after: "🙂".repeat(2048) },
]) strictEqual(parse(delta), null);
