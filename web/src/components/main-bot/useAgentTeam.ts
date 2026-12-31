import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { controlWebChatTurn } from "../../api/client";
import { mbFetch } from "../../api/mainBotClient";
import type { WebChatInteraction } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";

export type SwarmLink = {
  names?:string[]; armed?:boolean; attention?:boolean; board_id?:string;
  id:string; label:string; topic:string; channel:string; parent:string; roster:string[]; archived:string; phase?:string;
};
export type SwarmTarget = {project:string; parent:string; member:string; turn:string; approval?:string};
export type TeamSection = "members" | "agenda" | "browser" | "feed" | "links";
export type Comparison = {group: string} | {message_id: string; checkout_id: string; excerpt: string};
export type Schedule = {
  id:string; phase:string; armed:boolean; related?:string; related_turn?:string; message:string; branch:string; checkout_id:string;
  count:number; delay:number; due:number; expires:number; reason?:string; kind:"after"|"timer"; backend:string;
  runs:{turn:string;member:string;at:number}[];
};
export type RepairGoal = {
  armed?:boolean; background?:boolean; rounds?:number; history?:{turn:string;member:string;source:string}[];
  id:string; source:string; checkout_id:string; brief:string; member:string; turn:string; phase:string;
  reason?:string; paused:boolean; expires:number; replay?:string; report_digest?:string;
};
type Receipt = {at:string;source:string;label:string;version:string;checkout_id:string;head:string};
type Group = {id: string; winner: string; created: string};
export type TeamTurn = {
  purpose?:string; changed_files?: number | null; turn_id: string; current_attempt_id: string; created: string; updated_at: string; state: string;
  action_id: string; action: string; message: string; answer: string; area: string; previous: string;
  helpers?: {id:string; name:string; state:string; parent_attempt:string; source:string; attempt?:string}[];
  active: boolean; interactions: WebChatInteraction[]; acceptance?: {id: string; at: string; version: string};
};
export type Member = {
  id: string; name: string; role: string; backend: string; checkout_id: string; branch: string; turns: TeamTurn[];
};

export const teamRequestId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,"0")).join("");
export const latest = (m: Member) => m.turns[m.turns.length - 1];
export const providerName = (m: Member) => m.backend === "codex-headless" ? "Codex" : "Antigravity CLI";
export const useTeamText = () => {
  const { language } = useUiPreferences();
  return (zh: string, en: string) => language === "zh-CN" ? zh : en;
};

export function useAgentTeam(project: string, parent: string, enabled: boolean, refreshOverview: () => Promise<unknown>) {
  const path = "/threads/" + encodeURIComponent(parent) + "/team";
  const scope = JSON.stringify([project, parent]);
  const current = useRef(scope);
  current.current = scope;
  const [feed, setFeed] = useState<{scope: string; accepted?:Receipt; members: Member[]; swarms:SwarmLink[]; groups: Group[]; goals: RepairGoal[]; agenda:Schedule[]}>();
  const [proposal, propose] = useState<{scope:string; text:string; lite?:boolean; nonce:string; intent:"review"|"launch"|"update"|"single"}>();
  const [opened, openSwarm] = useState<{scope:string; id:string}>();
  const [modal, show] = useState<{scope: string; value: Comparison}>();
  const [page, navigate] = useState<{scope:string; section:TeamSection}>({scope,section:"members"});
  const visit = (section:TeamSection) => {
    if (current.current === scope) {
      if (section!=="members") openSwarm(undefined);
      navigate({scope,section});
    }
  };
  const [focus, pin] = useState({scope, member: "", turn: ""});
  const compare = (value?: Comparison) => {
    if (current.current === scope) show(value && {scope, value});
  };
  const [recipient, setRecipient] = useState<{scope:string; id:string}>();
  const [drafts, setDrafts] = useState<Record<string,string>>({});
  const draftKey=(id:string)=>JSON.stringify([scope,id]);
  const address=(id:string, note?:string)=>{
    if(current.current!==scope) return;
    setRecipient(id ? {scope,id} : undefined);
    const key=draftKey(id);
    if(note) setDrafts(prev=>({...prev,[key]:[prev[key],note].filter(Boolean).join("\n\n")}));
  };
  const [problem, setProblem] = useState({ scope, message: "" });
  const [busy, setBusy] = useState("");
  const pending = useRef("");
  const request = useRef<{key:string; id:string}>();
  const [fetchError, setFetchError] = useState({ scope, message: "" });
  const seq = useRef(0);
  const members = useMemo(() => feed?.scope === scope ? feed.members : [], [feed, scope]);
  const approvals = useMemo(() => members.flatMap(m => latest(m).interactions.filter(i => i.status === "pending")
    .map(i => ({ ...i, request: { ...i.request, team_member: m.name, team_branch: m.branch, team_brief: latest(m).message } }))), [members]);
  const goals = useMemo(() => feed?.scope === scope ? feed.goals : [], [feed, scope]);
  const agenda = feed?.scope === scope ? feed.agenda : [];
  const active = goals.filter(g => ["repair","regression"].includes(g.phase) && (!g.paused || Date.now() >= g.expires * 1000));
  const swarms = feed?.scope===scope ? feed.swarms : [];
  const running = members.some(m => latest(m).active) || active.length > 0 || agenda.some(j => j.phase === "pending" && j.armed)
    || swarms.some(s=>!s.archived && s.phase==="pending");
  const ticks = JSON.stringify(active.filter(g => !g.background && (
    !members.some(m => m.id === g.member && latest(m).active) || Date.now() >= g.expires * 1000
  )).map(({id, checkout_id}) => ({id, checkout_id})));
  const refresh = useCallback(async () => {
    if (current.current !== scope) return;
    const id = ++seq.current;
    try {
      const data = await mbFetch<{accepted?:Receipt;members: Member[]; swarms?:SwarmLink[]; groups?: Group[]; goals?: RepairGoal[]; agenda?:Schedule[]}>(project, path);
      if (id === seq.current && Array.isArray(data.members)) {
        setFeed({ scope, accepted:data.accepted, members: data.members, swarms:data.swarms || [], groups: data.groups || [], goals:data.goals || [], agenda:data.agenda || [] });
        setFetchError({ scope, message: "" });
      }
    } catch (e) {
      if (id === seq.current) {
        setFeed(undefined);
        setFetchError({ scope, message: String(e) });
      }
    }
  }, [project, path, scope]);
  useEffect(() => {
    if (!enabled && !running) return;
    void refresh();
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, running ? 1500 : 10000);
    window.addEventListener("focus", refresh);
    window.addEventListener("zf:dashboard-session-ready", refresh);
    return () => {
      ++seq.current;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("zf:dashboard-session-ready", refresh);
    };
  }, [enabled, refresh, running]);
  useEffect(() => {
    if (!enabled || ticks === "[]") return;
    let live = true, sending = false;
    const advance = async () => {
      if (document.hidden || sending || !live || pending.current) return;
      sending = true;
      try {
        for (const tick of JSON.parse(ticks)) {
          if (!live) break;
          await mbFetch(project, path, {method:"POST", body:{action:"delivery_tick", ...tick}});
        }
        if (live) await refresh();
      } catch (e) {
        if (live) setProblem({scope, message:String(e)});
      } finally { sending = false; }
    };
    void advance();
    const timer = window.setInterval(advance, 3000);
    return () => { live = false; window.clearInterval(timer); };
  }, [enabled, ticks, project, path, refresh, scope]);
  const perform = async (fn: () => Promise<unknown>) => {
    if (pending.current || current.current !== scope) return false;
    setBusy(scope);
    pending.current = scope;
    setProblem({ scope, message: "" });
    try {
      await fn();
      return current.current === scope;
    } catch (e) {
      setProblem({ scope, message: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      pending.current = "";
      setBusy("");
      if (current.current === scope) {
        void refresh();
        void refreshOverview();
      }
    }
  };
  const act = (body: Record<string, unknown>) => perform(async () => {
    // A network failure after dispatch must not launch a second turn on retry.
    const key = JSON.stringify([scope, body]);
    if (request.current?.key !== key) request.current = { key, id: teamRequestId() };
    const reply = await mbFetch<{ok: boolean; reason?: string; member?:string; link?:{swarm:string}}>(project, path, {
      method: "POST", body: { request_id: request.current.id, ...body },
    });
    request.current = undefined;
    if (!reply.ok) throw new Error(reply.reason || "Collaboration action failed.");
    if (body.action==="swarm_launch" && reply.link && current.current===scope) {
      openSwarm({scope,id:reply.link.swarm});
      propose(undefined);
    }
    if ((body.action==="interview" || body.action==="dispatch") && reply.member && current.current===scope) {
      pin({scope,member:reply.member,turn:""});
      if (body.action==="dispatch") propose(undefined);
      visit("members");
    }
  });
  const stop = (turn: TeamTurn) => perform(() => controlWebChatTurn(project, turn.turn_id, {
    operation: "cancel", idempotency_key: "team-stop-" + turn.turn_id, expected_attempt_id: turn.current_attempt_id,
  }));
  return { members, swarms, accepted:feed?.scope===scope ? feed.accepted : undefined, goals, agenda, approvals, act, refresh, stop, running, path, project, parent,
    address, recipient: recipient?.scope===scope ? recipient.id : "",
    draftFor: (id:string) => drafts[draftKey(id)] || "",
    writeDraft: (id:string, text:string) => setDrafts(prev=>({...prev,[draftKey(id)]:text})),
    swarmDraft: proposal?.scope === scope ? proposal : undefined,
    openedSwarm: opened?.scope===scope ? opened.id : undefined,
    suggestSwarm: (text:string, intent:"review"|"launch"|"update"|"single"="review") => {
      if (current.current !== scope) return;
      openSwarm(undefined);
      const goal=text.trim().replace(/^[@/]swarm\s+/i,"");
      const lite=intent==="launch" && /^lite(\s|$)/i.test(goal);
      propose({scope,intent,lite,text:lite ? goal.slice(4).trim() : goal,nonce:teamRequestId()});
      visit("members");
    },
    viewSwarm: (id:string,keepDraft=false) => {
      if (current.current !== scope) return;
      if (!keepDraft) propose(undefined);
      pin({scope,member:"",turn:""});
      openSwarm(id ? {scope,id} : undefined);
      visit("members");
    },
    editAssignment: (text:string, intent?:"single"|"launch") => propose(prev =>
      prev?.scope===scope ? {...prev, text, intent:intent || prev.intent} : prev),
    clearSwarmDraft: () => propose(undefined),
    compare, comparison: modal?.scope === scope ? modal.value : undefined,
    groups: feed?.scope === scope ? feed.groups : [], selection: focus.scope === scope ? focus : undefined,
    section: page.scope === scope ? page.section : "members" as TeamSection, visit,
    focus: (member: string, turn="") => { propose(undefined); openSwarm(undefined); pin({scope, member, turn}); visit("members"); },
    busy: busy === scope, error: (problem.scope === scope && problem.message)
      || (fetchError.scope === scope ? fetchError.message : "") };
}

export type AgentTeam = ReturnType<typeof useAgentTeam>;

// Parse a local draft only. Sharing and dispatch require a separate confirmation.
export function swarmCommand(team:AgentTeam, text:string) {
  const explicit=text.match(/^\/(assign|team)(?:\s+([\s\S]+))?$/i);
  if (explicit) return {text:explicit[2] || "", intent:explicit[1].toLowerCase()==="assign" ? "single" as const : "launch" as const};
  if (/^(?:请|帮我|请帮我)?(?:让|安排|派)?(?:一[位名个]成员|单人派工)(?:检查|评审|修改|优化|完成|设计|实现|分析|验证|处理|[\s，,:：])/.test(text))
    return {text,intent:"single" as const};
  if (/^(?:请|帮我|请帮我)?(?:让|安排)?(?:团队一起|团队协作|多人协作|团队并行)(?:检查|评审|修改|优化|完成|设计|实现|分析|验证|处理|[\s，,:：])/.test(text))
    return {text,intent:"launch" as const};
  const command = text.match(/^\/swarm(?:\s+(update|change|调整|更新))?(?:\s+([\s\S]+))?$/i);
  if (command) return {text:command[2] || "", intent:command[1] ? "update" as const : "launch" as const};
  if (team.swarms.some(s=>s.phase==="pending") && /swarm/i.test(text)
      && /^(新要求|调整|修改|更改|更新|change\b|update\b|revise\b)/i.test(text)) {
    return {text,intent:"update" as const};
  }
}

// Focus the original card without triggering a decision. If it has expired,
// show the recorded turn instead of navigating to a different pending action.
export function useSwarmReturn(team: AgentTeam, target: (SwarmTarget & {consumed: () => void}) | undefined,
  shell: React.RefObject<HTMLElement>, showChat: () => void, showTeam: () => void) {
  useEffect(() => {
    if (!target || target.project !== team.project || target.parent !== team.parent) return;
    const member = team.members.find(m => m.id === target.member);
    if (!member?.turns.some(t => t.turn_id === target.turn)) return;
    const card = target.approval && shell.current?.querySelector<HTMLElement>(
      `[data-recovery-id="${CSS.escape(target.approval)}"]`);
    if (card) {
      showChat();
      card.tabIndex = -1;
      card.focus({preventScroll: true});
      card.scrollIntoView({block: "center"});
    } else {
      team.focus(member.id, target.turn);
      showTeam();
    }
    target.consumed();
  }, [target, team.project, team.parent, team.members]);
}
