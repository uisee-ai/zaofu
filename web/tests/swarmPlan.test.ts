import { authorCount, decisionPrompt, suggestPlan, writerPlan } from "../src/components/main-bot/swarmPlan.js";

function assert(ok:unknown,message:string):asserts ok {
  if(!ok) throw new Error(message);
}
const trees=["messages","rows"].map(k=>({id:k,branch:"codex/swarm-"+k,linked:true,head:"abc",name:k,path:"/"+k}));
const paths=["app/messages.mjs","app/rows.mjs","app/rows.test.mjs","app/messages.test.mjs","app/combined.test.mjs"];
const goal="两位成员分别修改 app/rows.mjs 和 app/messages.mjs。";
const draft=suggestPlan(goal,authorCount(goal),trees,paths,["pm","Qa"]);
assert(draft.lead==="PM-2" && draft.qa==="QA-2","Avoid existing names");
const [a,b]=draft.assignments;
assert(a.name==="Rows" && a.tree==="rows" && b.tree==="messages","Match checkout by file instead of position");
assert(draft.combined===paths[4] && a.test===paths[2] && b.test===paths[3],"Propose distinct tests");
assert(!writerPlan([a,b],trees,draft.combined).problem,"Ready to confirm");
assert(writerPlan([a,b],trees,"").problem==="missing","Require an integration test");
assert(writerPlan([a,b],trees.slice(1),draft.combined).problem==="missing","Reject stale checkouts");
assert(writerPlan([a,{...b,tree:a.tree}],trees,draft.combined).problem==="tree","Never share a checkout");
for(const files of [a.files,a.test,b.test,draft.combined]) {
  assert(writerPlan([a,{...b,files}],trees,draft.combined).problem==="overlap","Prevent overlapping writes");
}
for(const files of ["../app/a","/home/file","dir//a",".git/config","*.ts"]) {
  assert(writerPlan([{...a,files}],trees,"").problem==="path","Reject unsafe file "+files);
}
assert(suggestPlan("read only",2,trees,paths,[]).assignments.every(r=>!r.tree&&!r.files),"Do not infer unrelated writes");
const ambiguous=suggestPlan(goal,2,[...trees,trees[1]],[...paths,"test_rows.py"],[]);
assert(!ambiguous.assignments[0].tree && !ambiguous.assignments[0].test,"Require manual disambiguation");
assert(authorCount("with 3 authors")===3 && authorCount("一位成员")===1,"Respect explicit worker counts");
assert(decisionPrompt("行号？\nA. 文件行\nB. 数据行").choices.length===2,"Use explicit choices");
assert(!decisionPrompt("Which row?").choices.length && !decisionPrompt("A. File\nB. File").choices.length,"Never invent choices");
assert(decisionPrompt("Which row?\nA. File\nB. Data").prompt==="Which row?","Show each option only once");

const mixed=decisionPrompt("粘贴有效和无效邮箱时，提交应选 A 整批阻止，还是 B 只发有效项？");
assert(mixed.choices.join("/")==="整批阻止/只发有效项" && mixed.prompt.endsWith("应选"),"Inline alternatives must be explicit");
assert(!decisionPrompt("请选择 A 开启，还是 B 开启？").choices.length,"Reject duplicates");
assert(!decisionPrompt("选 A 保留，还是 B 删除或 C 隐藏？").choices.length,"Do not hide a third alternative");
assert(!decisionPrompt("请选择是否发送有效邮箱？").choices.length,"Do not invent policy");

const lastAvailable=suggestPlan(goal,2,[trees[0],{...trees[1],branch:"isolated"}],paths,[]);
assert(lastAvailable.assignments[0].tree==="rows","Fill the sole unassigned worktree after explicit matches");
