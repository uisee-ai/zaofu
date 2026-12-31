import {
  MAIN_BOT_PROVIDERS,
  normalizeProviderId,
  providerLabel,
  toTerminalProvider,
} from "../src/components/main-bot/types.js";
import { sanitizeAssistantControlReply } from "../src/components/main-bot/turnProjection.js";

function assert(condition: unknown, message: string): void {
  if (!condition) throw new Error(message);
}

assert(MAIN_BOT_PROVIDERS[0]?.id === "codex-headless", "Codex should be first in provider catalog");
assert(normalizeProviderId(undefined) === "codex-headless", "Empty provider should default to codex-headless");
assert(normalizeProviderId("") === "codex-headless", "Blank provider should default to codex-headless");
assert(normalizeProviderId("claude-headless") === "claude-headless", "Explicit claude provider preserved");
assert(providerLabel(undefined) === "Codex", "Default provider label should be Codex");
assert(toTerminalProvider(undefined) === "codex", "Default terminal handoff provider should be codex");

const proseWithPlan = [
  "Matched the best workflow route for TASK-001.",
  "",
  "```json",
  '{"plan_request":{"subject_type":"task_workflow","question":"Start route?","options":[{"id":"a","label":"Light Delivery"}]}}',
  "```",
].join("\n");
assert(
  sanitizeAssistantControlReply(proseWithPlan) === "Matched the best workflow route for TASK-001.",
  "Control plan_request fence should be stripped while keeping prose",
);

const jsonOnlyProposal = '```json\n{"action_proposal":{"action":"workflow-start","payload":{"task_id":"TASK-001"}}}\n```';
assert(
  sanitizeAssistantControlReply(jsonOnlyProposal) === "Structured confirmation options are ready below.",
  "Pure control JSON should yield concise confirmation cue",
);
const cue = "请在下方确认选项。";
assert(sanitizeAssistantControlReply('{"plan_request":{"subject_type":"channel_setup"}}', cue) === cue,
  "A Channel card without prose should use the localized confirmation cue");
assert(sanitizeAssistantControlReply(proseWithPlan, cue) === "Matched the best workflow route for TASK-001.",
  "Localization must not replace assistant prose");

const regularCodeBlock = "Here is sample JSON:\n```json\n{\"hello\": \"world\"}\n```";
assert(
  sanitizeAssistantControlReply(regularCodeBlock) === regularCodeBlock,
  "Ordinary JSON code blocks must remain untouched",
);
console.log("mainBotDefaultsAndControlReply.test.ts OK");

