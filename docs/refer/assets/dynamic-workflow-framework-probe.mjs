// Offline comparison for the research memo. Only the injected mock host records effects.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { appendFileSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

function source(envKey, file) {
  const root = process.env[envKey];
  assert.ok(root, "Set " + envKey + " to the matching source checkout from the research memo");
  return import(pathToFileURL(resolve(root, file)).href);
}

const { runWorkflowScript } = await source("PI_WORKFLOW_SOURCE", "src/sandbox.ts");
const { parallel, pipeline } = await source("PI_WORKFLOW_SOURCE", "src/scheduler.ts");
const { runWorkflowSource } = await source("CODEX_WORKFLOW_SOURCE", "runner/src/runWorkflow.js");
const { Journal } = await source("CODEX_WORKFLOW_SOURCE", "runner/src/journal.js");

const memberProgram = [
  'const members = await agent("discover");',
  'return await pipeline(members,',
  '  item => agent("impl/" + item),',
  '  (receipt, item) => {',
  '    if (receipt !== "impl/" + item) throw new Error("wrong member");',
  '    return agent("verify/" + item);',
  '  });',
].join("\n");
const runtimes = {
  pi: agent => runWorkflowScript(memberProgram, { agent, parallel, pipeline }),
  codexPort: runAgent => runWorkflowSource(memberProgram, { runAgent }),
};

async function checkMembers(name, run) {
  const slowStarted = Promise.withResolvers();
  const releaseSlow = Promise.withResolvers();
  const verifiedA = Promise.withResolvers();
  const trace = [];
  const work = run(async prompt => {
    trace.push("start " + prompt);
    if (prompt === "impl/A") await slowStarted.promise;
    if (prompt === "impl/B") {
      slowStarted.resolve();
      await releaseSlow.promise;
    }
    trace.push("end " + prompt);
    if (prompt === "verify/A") verifiedA.resolve();
    return prompt === "discover" ? ["A", "B"] : prompt;
  });
  let timer;
  try {
    const deadline = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error("Verify A waited for Impl B")), 2500);
    });
    await Promise.race([verifiedA.promise, deadline]);
    assert.ok(trace.includes("start impl/B") && !trace.includes("end impl/B"));
  } finally {
    clearTimeout(timer);
    slowStarted.resolve();
    releaseSlow.resolve();
  }
  assert.deepEqual(Array.from(await work), ["verify/A", "verify/B"]);
  console.log(name, trace.join(" → "));

  const failed = await run(async prompt => {
    if (prompt === "discover") return ["A", "B"];
    if (prompt === "verify/A") throw new Error("required evidence missing");
    return prompt;
  });
  assert.deepEqual(Array.from(failed), [null, "verify/B"]);
  const calls = [];
  const empty = await run(async prompt => { calls.push(prompt); return []; });
  assert.deepEqual(Array.from(empty), []);
  assert.deepEqual(calls, ["discover"]);
  console.log(name, "failure", JSON.stringify(failed), "empty", JSON.stringify(empty), "calls", calls);
}

const replayProgram = [
  'const rows = [];',
  'for (const id of ["A", "B"]) {',
  '  const prompt = args.bindTarget ? id + "@" + args.target : id;',
  '  rows.push(await agent(prompt, { cwd: args.target }));',
  '}',
  'return rows;',
].join("\n");

async function journalChild(mode, directory, target) {
  const journal = new Journal(join(directory, "journal.jsonl"), { reuse: true });
  await journal.load();
  const rows = await runWorkflowSource(replayProgram, {
    journal, args: { target, bindTarget: mode === "bound" },
    runAgent: async (prompt, options) => {
      appendFileSync(join(directory, "mock-host.jsonl"), JSON.stringify([prompt, options.cwd]) + "\n");
      if (mode === "crash" && prompt === "B") process.exit(19);
      return options.cwd;
    },
  });
  console.log(JSON.stringify(rows));
}

function checkJournal(directory) {
  function launch(mode, target = "v1") {
    const args = [fileURLToPath(import.meta.url), mode, directory, target];
    const proc = spawnSync(process.execPath, args, { encoding: "utf8" });
    assert.equal(proc.status, mode === "crash" ? 19 : 0, proc.stderr);
    if (mode !== "crash") return JSON.parse(proc.stdout);
  }
  function readLog(name) {
    return readFileSync(join(directory, name), "utf8").trim().split("\n").map(line => JSON.parse(line));
  }
  launch("crash");
  assert.deepEqual(readLog("mock-host.jsonl"), [["A", "v1"], ["B", "v1"]]);
  assert.equal(readLog("journal.jsonl").length, 1);
  assert.deepEqual(launch("resume"), ["v1", "v1"]);
  const effects = readLog("mock-host.jsonl");
  assert.deepEqual(effects, [["A", "v1"], ["B", "v1"], ["B", "v1"]]);
  console.log("after restart", JSON.stringify(effects));
  const stale = launch("retarget", "v2");
  assert.deepEqual(stale, ["v1", "v1"]);
  assert.deepEqual(readLog("mock-host.jsonl"), effects);
  console.log("target v2, shared journal", JSON.stringify(stale), "new host calls", 0);
  assert.deepEqual(launch("bound", "v2"), ["v2", "v2"]);
  assert.deepEqual(readLog("mock-host.jsonl").slice(effects.length), [["A@v2", "v2"], ["B@v2", "v2"]]);
  console.log("target v2 named in prompt", "new host calls", 2);
}

const [mode, directory, target] = process.argv.slice(2);
if (mode) {
  await journalChild(mode, directory, target);
} else {
  for (const [name, run] of Object.entries(runtimes)) await checkMembers(name, run);
  const temp = mkdtempSync(join(tmpdir(), "zf-workflow-reference-"));
  try {
    checkJournal(temp);
  } finally {
    rmSync(temp, { recursive: true, force: true });
  }
}
