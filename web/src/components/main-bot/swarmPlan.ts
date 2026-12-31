import type { ChatWorktree } from "../../api/mainBotClient";

export type Assignment = { name:string; tree:string; files:string; test:string };

export function authorCount(goal:string, fallback=2) {
  const match = /(?:^|[^0-9])([1-6一二三四五六两])\s*(?:[名个位组]?\s*(?:作者|成员|工作者)|人|workers?\b|authors?\b|agents?\b)/i.exec(goal);
  if (match) return Number(match[1]) || (match[1]==="两" ? 2 : "一二三四五六".indexOf(match[1])+1);
  return fallback;
}

export const testFile = (path:string) => /^(?:.+\.(?:test|spec)\.[cm]?js|(?:test_.+|.+_test)\.py)$/.test(path.split("/").pop() || "");
const relative = (path:string) => !!path && path.length<=160 && !/[*?[\]{}\\:\x00-\x1f]/.test(path)
  && path.split("/").every(part=>!["",".","..",".git"].includes(part));
const stem = (path:string) => (path.split("/").pop() || "").toLowerCase().replace(/^test_/,"")
  .replace(/(?:_test|\.(?:test|spec))?\.[^.]+$/,"");
const filesOf = (row:Assignment) => row.files.split("\n").map(f=>f.trim()).filter(Boolean);
const only = <T,>(items:T[]) => items.length===1 ? items[0] : undefined;

// Suggestions are drafts. Never turn a directory or a fuzzy filename into write permission.
export function suggestPlan(goal:string, count:number, trees:ChatWorktree[], paths:string[], existing:string[]) {
  const mentioned = new Set(goal.match(/[\p{L}\p{N}_./-]+\.[a-z0-9]+/giu) || []);
  const files=[...mentioned].filter(f=>paths.includes(f) && relative(f) && !testFile(f));
  const tests=paths.filter(p=>testFile(p) && relative(p));
  const used=new Set(existing.map(name=>name.toLowerCase()));
  function unique(name:string) {
    let value=name;
    for(let i=2;used.has(value.toLowerCase());i++) value=name+"-"+i;
    used.add(value.toLowerCase());
    return value;
  }
  const lead=unique("PM"),qa=unique("QA");
  const assignments=Array.from({length:count},(_,i)=>{
    const file=files.length===count ? files[i] : "";
    const key=stem(file);
    const match=key && only(trees.filter(t=>t.branch.toLowerCase().split(/[/_.-]/).includes(key)));
    const tree=match || (trees.length===1 && count===1 ? trees[0] : undefined);
    const label=/^[a-z][a-z0-9_-]{0,30}$/.test(key) ? key[0].toUpperCase()+key.slice(1) : "Worker-"+(i+1);
    return {name:unique(label),tree:tree?.id || "",files:file,test:only(tests.filter(p=>stem(p)===key)) || ""};
  });
  // Only prefill the last remaining match when every author has an explicit file.
  const missing=only(assignments.filter(a=>!a.tree));
  const remaining=only(trees.filter(t=>!assignments.some(a=>a.tree===t.id)));
  if(missing && remaining && assignments.every(a=>a.files) && trees.length===count)
    missing.tree=remaining.id;
  const combined=only(tests.filter(p=>/^(combined|integration|e2e)$/.test(stem(p)))) || "";
  return {lead,qa,assignments,combined};
}

export function writerPlan(rows:Assignment[], trees:ChatWorktree[], combined:string) {
  const workers=rows.map(row=>{
    const tree=trees.find(t=>t.linked && t.id===row.tree);
    return {name:row.name.trim(),checkout_id:tree?.id,head:tree?.head,files:filesOf(row),test:row.test.trim()};
  });
  const tests=workers.map(w=>w.test);
  if(rows.length>1 || combined) tests.push(combined.trim());
  const paths=workers.flatMap(w=>w.files);
  const problem=workers.some(w=>!w.checkout_id || !w.head || !w.files.length) || tests.some(t=>!t) ? "missing"
    : new Set(workers.map(w=>w.checkout_id)).size!==rows.length ? "tree"
    : new Set(paths).size!==paths.length || paths.some(p=>tests.includes(p)) ? "overlap"
    : workers.some(w=>w.files.length>12) || !paths.every(relative) || !tests.every(p=>relative(p) && testFile(p)) ? "path" : "";
  return {workers,problem};
}

// Present only explicit alternatives supplied in the question. Never preselect an answer.
export function decisionPrompt(question:string) {
  const inline=question.trim().match(/^(.+?(?:选|选择|确认|[：:]|choose))\s*A(?:[.、:：)）]\s*|\s+)([^，,。？！?\n]{1,80})[，,]\s*(?:还是|或者|或|or)\s*B(?:[.、:：)）]\s*|\s+)([^，,。？！?\n]{1,80})[？?]?$/i);
  if(inline){
    const choices=inline.slice(2).map(s=>s.trim());
    if(choices.every(Boolean) && choices[0]!==choices[1] && !/(?:或|还是|\bor\s+)\s*C[.、:：)）\s]/i.test(inline[3]))
      return {prompt:inline[1].trim(),choices};
  }
  const head:string[]=[];
  const choices:string[]=[];
  for(const line of question.split("\n")){
    const option=line.trim().match(/^(?:[A-F]|\d)[.、:：)）]\s*(.{1,100})$/i);
    if(option) choices.push(option[1]);
    else head.push(line);
  }
  return choices.length>=2 && choices.length<=6 && new Set(choices).size===choices.length
    ? {prompt:head.join("\n").trim(),choices} : {prompt:question,choices:[]};
}
