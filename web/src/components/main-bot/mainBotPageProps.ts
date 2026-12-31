import type { RecentEvent } from "../../api/types";
import type { TerminalHandoffRequest } from "../terminal/TerminalDrawer";
import type { SwarmTarget } from "./useAgentTeam";

export interface MainBotPageProps {
  workspaceTools?: React.ReactNode;
  projectId: string;
  projectName: string;
  defaultBackend?: string;
  onHistoryLoaded: (projectId: string) => void;
  events: RecentEvent[];
  onOpenTerminal: (handoff?: TerminalHandoffRequest) => void;
  consumeWorkItem?: () => string;
  consumeTerminalQuote?: (project: string, target: string) => string;
  onOpenPage?: (page: string) => void;
  onOpenTask?: (taskId: string) => void;
  swarmTarget?: SwarmTarget & { consumed: () => void };
  externalThreadId?: string;
  externalThreadNonce?: number;
  externalNewChatNonce?: number;
  openStash: boolean;
  onStashOpened: () => void;
}
