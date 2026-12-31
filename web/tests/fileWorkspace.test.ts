import assert from "node:assert/strict";
import { localDocumentLink } from "../src/components/agent-session/previewRegistry.js";
import { closeTab, fileKind, fileLink, fileQuote, openTab, updateTab } from "../src/components/main-bot/fileWorkspace.js";
import { highlight } from "../src/components/main-bot/fileTokens.js";

const root = "/work/studio";
assert.deepEqual(fileLink("game.ts#L42", root), {path:"game.ts", line:42});
assert.deepEqual(fileLink("./code.ts#L42", root, "docs/readme.md"), {path:"docs/code.ts", line:42});
assert.deepEqual(fileLink("/work/studio/dev%20notes.md#L2", root, "docs/readme.md"), {path:"dev notes.md", line:2});
assert.equal(localDocumentLink("game.ts#L42")?.ref.anchor, "#L42");
assert.equal(localDocumentLink("game.ts#L42")?.ref.path, "game.ts");
for (const path of ["game.ts#L0","a.ts#L-1","a.ts#L5?a","a.ts#L3#L5","a.ts?raw=1#L3","https://host/a.ts#L3",
  "/other/a.ts#L3","%2e%2e/a.ts#L3","a.ts%23L3","a.ts#L200000000","a.ts#other","./.git/config#L2"]) {
  assert.equal(fileLink(path,root), undefined, path);
}
assert.equal(fileKind("x.HTM"), "html");
assert.equal(fileKind("x.markdown"), "markdown");
assert.equal(fileKind("x.ts"), "code");
let tabs = openTab({tabs:[],scope:"one"},{path:"x.md"});
assert.equal(tabs.tabs[0].mode, "preview");
tabs = openTab(tabs, {path:"x.md",line:2}, true);
assert.equal(tabs.tabs[0].mode, "source");
const pin = tabs.active!;
tabs = openTab(tabs, {path:"x.ts"});
tabs = openTab(tabs, {path:"b.ts"});
assert.deepEqual(tabs.tabs.map(t=>t.path), ["x.md","b.ts"]);
tabs = openTab(tabs, {path:"x.md",comparison:"turn-2"});
assert.notEqual(tabs.active, pin);
tabs = updateTab(tabs, tabs.active!, {pinned:true});
tabs = closeTab(tabs, pin);
assert.equal(tabs.tabs[0].comparison, "turn-2");
assert.equal(closeTab(tabs, tabs.active!).active, undefined);
const quote = fileQuote("x.ts","first\nsecond","old · 8abb",42,43);
assert.equal(quote.label, "x.ts#L42-L43");
assert.match(quote.value,/old · 8abb/);
assert.ok(quote.value.endsWith("> first\n> second"));
const code = "/* multi\nline */\nconst value = '<img src=x>';\n";
const rows = highlight("game.ts",code)!;
assert.equal(rows.map(r=>r.map(s=>s.text).join("")).join("\n"),code);
assert.ok(rows[1].some(s=>s.style.includes("comment")));
assert.ok(rows[2].some(s=>s.style.includes("keyword")));
assert.equal(highlight("demo.ts","x".repeat(5100)),undefined);
console.log("File preview navigation, quoting and tokenization passed");
for (const file of ["frog.png","splash.JPEG","cover.webp","art.svg","screen.gif","rules.pdf"]) {
  assert.equal(localDocumentLink(file)?.ref.path, file);
  assert.equal(fileKind(file), file.endsWith("pdf") ? "pdf" : "image");
  assert.equal(openTab({tabs:[],scope:"media"},{path:file,line:1}).tabs[0].mode,"preview");
}
