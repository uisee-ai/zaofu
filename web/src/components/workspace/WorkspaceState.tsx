import type { ReactNode } from "react";
import { Hash, LockKeyhole, RefreshCw, TriangleAlert } from "lucide-react";
import "./WorkspaceState.css";

type Motif = "channels" | "locked" | "timeline" | "unavailable";

function StateIllustration({ motif }: { motif: Motif }) {
  const timeline = motif === "timeline";
  const Icon = motif === "channels" ? Hash : motif === "locked" ? LockKeyhole : TriangleAlert;
  return (
    <svg className="workspace-state-art" viewBox="0 0 180 104" aria-hidden="true" fill="none"
      stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <g opacity=".24">
        <path d="M16 67h148M30 84h120M32 26h6m-3-3v6M144 18h8m-4-4v8" />
        <circle cx="158" cy="49" r="2" />
        <circle cx="24" cy="46" r="1.5" />
      </g>
      {timeline ? <>
        <rect x="34" y="17" width="112" height="69" rx="10" className="ws-art-paper" />
        <path d="M46 30h27m5 0h8M46 73h12m5 0h14" opacity=".4" strokeWidth="3" />
        <path d="M34 54h25q7 0 10-5l3-5q3-5 10-5h15q6 0 9 6l5 11q3 6 10 6h25" strokeWidth="2"/>
        {[[49,54],[90,39],[130,62]].map(([cx,cy]) => <g key={cx}>
          <circle className="ws-art-pulse" cx={cx} cy={cy} r="10" fill="currentColor" stroke="none"/>
          <circle cx={cx} cy={cy} r="5" className="ws-art-node" strokeWidth="2"/>
        </g>)}
      </> : <>
        {motif === "unavailable" ? <g>
          <path d="M53 46h13a7 7 0 0 0 7-7v-5a7 7 0 0 1 7-7h23M73 39v19q0 7 7 7h15" strokeWidth="2" />
          <rect x="30" y="34" width="25" height="25" rx="7" className="ws-art-back"/>
          <rect x="103" y="15" width="25" height="25" rx="7" className="ws-art-paper"/>
          <path d="M110 27h11M43 42v9m-4-4h8" strokeWidth="2" />
        </g> : <>
        <g transform="rotate(-9 83 53)">
          <rect x="39" y="22" width="87" height="56" rx="9" className="ws-art-back" />
        </g>
        <path className="ws-art-paper" d="M64 29h65a9 9 0 0 1 9 9v35a9 9 0 0 1-9 9h-45L68 92V82h-4a9 9 0 0 1-9-9V38a9 9 0 0 1 9-9Z"/>
        <circle cx="70" cy="45" r="5" fill="currentColor" opacity=".34" stroke="none" />
        <path d="M83 44h38M68 59h44m-44 9h23" opacity=".32" strokeWidth="3.5"/>
        </>}
        <g className="ws-art-symbol">
          <rect x="108" y="56" width="37" height="37" rx="11" fill="currentColor" stroke="var(--panel)" strokeWidth="3"/>
          <Icon x="116" y="64" width="21" height="21" stroke="var(--brand-foreground)" strokeWidth="2" />
        </g>
      </>}
    </svg>
  );
}

export function WorkspaceState({ motif, title, children, action, compact, inset, testId, busy }: {
  motif: Motif;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
  inset?: boolean;
  testId?: string;
  busy?: boolean;
}) {
  const error = motif === "unavailable";
  return (
    <div className={`workspace-state${compact ? " is-compact" : ""}${inset ? " is-inset" : ""}`}
      role={error ? "alert" : "status"} aria-busy={busy} data-testid={testId}>
      {!inset ? <StateIllustration motif={motif} /> : error
        ? <TriangleAlert aria-hidden size={17} /> : <RefreshCw aria-hidden size={15} />}
      <div className="workspace-state-text">
        <h2>{title}</h2>
        {children}
      </div>
      {action}
    </div>
  );
}

export function RetryRead({ onClick, label }: { onClick: () => void; label: string }) {
  return <button type="button" className="state-retry" onClick={onClick}>
    <RefreshCw aria-hidden size={14} />{label}
  </button>;
}
