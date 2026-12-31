import { useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import { useTeamText } from "../main-bot/useAgentTeam";
import { SwarmControls } from "./SwarmControls";
import type { Swarm } from "./ChannelSwarm";
import type { Board, Post } from "./SwarmBoard";

function manual(board:Board) {
  const grant=board.test_grant;
  return !grant || grant.closed || grant.until*1000<=Date.now();
}

export function needsDecision(board:Board) {
  return board.phase==="pending" && board.armed && !!(board.clarification || board.pause
    || board.posts.some(p=>!p.superseded && p.state==="awaiting_check" && p.check && manual(board)));
}

export function SwarmDecision({board,swarm,enabled,project,refresh,chat=false}:{
  board:Board; swarm:Swarm; enabled:boolean; project:string; refresh:()=>Promise<void>; chat?:boolean;
}) {
  const l=useTeamText();
  const [busy,pending]=useState(false);
  const [error,fail]=useState("");
  const [recorded,record]=useState<Record<string,string>>({});
  if(!enabled || swarm.archived || !needsDecision(board)) return null;
  if(board.pause || board.clarification) return <SwarmControls {...{board,swarm,project,refresh,chat}}/>;
  const check = async (post:Post, review:NonNullable<Post['check']>) => {
    pending(true); fail("");
    try {
      if (post.stage==="team_verify") {
        await mbFetch(project, "/threads/"+encodeURIComponent(swarm.parent)+"/team", {
          method:"POST",body:{action:"swarm_board_check",id:board.id,swarm:swarm.id,channel:swarm.channel,
            topic:swarm.topic,check:review,confirmed:true},
        });
      } else {
        const {check:result}=await mbFetch<{check?:{tree:string;head:string;status:string;stale?:boolean}}>(project, "/threads/"+encodeURIComponent(post.sender)+"/review/checks", {
          method:"POST", body:{...review,confirmed:true},
        });
        if(result && (result.stale || result.tree!==review.tree || result.head!==review.head))
          throw new Error(l("版本已变化，请重新核对。","The version changed. Review it again."));
        if(result) record(prev=>({...prev,[JSON.stringify(review)]:result.status}));
      }
    } catch(e) { fail(String(e)); }
    finally { await refresh(); pending(false); }
  };
  return <>
    {error && <p role="alert">{error}</p>}
        {board.posts.map(p=>!p.superseded && p.state==="awaiting_check" && p.check && manual(board) &&
          <section key={p.number} className="zs-check">
            <b>{p.stage==="team_verify" ? l("在临时副本测试已复核的组合版本","Test the reviewed combination in a temporary copy")
              : "@"+board.names[p.sender]+" · "+l("在成员工作树运行测试","Run in the member checkout")}</b>
            {p.stage==="team_verify" && <small>{l("不会合并分支。测试通过后仍需 QA 复核。",
              "Branches stay separate. A passing test still requires QA review.")}</small>}
            <code>{p.check.command}</code>
            <details className="zs-version" open={!chat || undefined}>
              <summary>{swarm.members.find(m=>m.id===p.sender)?.branch || l("版本详情","Version details")} · {p.check.tree.slice(0,8)}</summary>
              <small>{l("执行位置","Checkout")} · {p.check.checkout_id} · {p.check.path}</small>
              <small>HEAD {p.check.head} · tree {p.check.tree} · blob {p.check.blob}</small>
            </details>
            {recorded[JSON.stringify(p.check)] ? <p role="status">{l("已记录测试结果，等待复核","Check recorded, waiting for review")} · {recorded[JSON.stringify(p.check)]}</p>
              : <><p>{l("将在主机执行此版本的项目代码。请先检查工作树和测试文件。",
              "Runs this version of project code on the host. Inspect the checkout and test file first.")}</p>
            <button type="button" className="zs-send" data-testid={p.stage==="team_verify"?"board-confirm-combined":"board-confirm-test"}
              disabled={busy||!enabled||!board.armed} onClick={()=>void check(p,p.check!)}>
              {l("确认运行此版本的测试","Run test on this version")}
            </button></>}
          </section>)}
  </>;
}
