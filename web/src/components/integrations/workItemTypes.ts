export const providers = { github: "GitHub", gitlab: "GitLab", linear: "Linear", jira: "Jira Cloud" };
export type Provider = keyof typeof providers;

export type RemoteItem = {
  key: string;
  binding: string;
  digest: string;
  qualified: string;
  title: string;
  state: string;
  status: string;
  revision: string;
  kind: string;
  reason: string;
  source: string;
  url: string;
  provider: Provider;
  labels: string[];
  parent: string;
  remote_id: string;
  children?: string[];
  partial?: boolean;
  assignee: string;
  identity: string;
  observed: number;
  freshness: string;
  project?: { id: string; name: string };
  number: string;
  link: {
    feature_id?: string;
    task_id?: string;
    task_ids?: string[];
    verified_count?: number;
    scope_conflict?: boolean;
    scope_version?: string;
    source_revision?: string;
    agent_id?: string;
    request_id?: string;
    run_id?: string;
    runtime_start?: {
      status: "failed" | "starting";
      failure_class?: "environment_resource_busy" | "runtime_start_failed";
      reason?: string;
      failure_event_id?: string;
    };
    accepted?: string;
    closure_confirmed?: boolean;
    delivery_reviewed?: boolean;
    route?: string;
    history?: {
      request_id: string;
      run_id: string;
      source_revision: string;
      task_id: string;
      task_ids?: string[];
      feature_id?: string;
    }[];
  };
};
