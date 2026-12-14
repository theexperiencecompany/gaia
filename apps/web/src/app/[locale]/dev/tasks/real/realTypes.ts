/** Stands in for the generated TaskResponse until the API publishes one: the shape GET /tasks/{id} returns. */

export type TaskWhenResponse =
  | { kind: "none" }
  | { kind: "date"; at: string }
  | { kind: "event" }
  | {
      kind: "repeat";
      rule: string;
      next_run?: string;
      timezone?: string | null;
    };

export interface GateResponse {
  kind: string;
  author: string;
  condition: string;
  display_condition: string;
  enabled: boolean;
  enforced: boolean;
  skipped_count: number;
  recent_skips: unknown[];
}

export interface SubscriptionResponse {
  id: string;
  trigger_name: string;
  trigger_data?: Record<string, unknown>;
  action: string;
  status: string;
  gate: GateResponse | null;
}

export interface WaitingResponse {
  on: "time" | "event" | "user" | "sub_todos" | "unplanned";
  question: {
    text: string;
    if_no_reply: "ask_again" | "proceed" | "hold";
    default_action: string | null;
    hold_checks: number;
  } | null;
}

export interface ExternalRefResponse {
  source: "gmail_thread" | "inbox_desk";
  id: string;
  account: string | null;
}

export interface TaskResponse {
  id: string;
  title: string;
  body: string;
  assignee: "user" | "gaia";
  active: boolean;
  completed: boolean;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  priority: "none" | "low" | "medium" | "high";
  delivery: "now" | "brief" | "silent";
  when: TaskWhenResponse;
  waiting: WaitingResponse | null;
  next_check_at: string | null;
  expires_at: string | null;
  run_state: string;
  parent_id: string | null;
  subtasks: unknown[];
  open_subtask_count: number;
  status_flags: ("action_needed" | "needs_reply" | "waiting_for_reply")[];
  subscriptions: SubscriptionResponse[];
  integration_ids: string[];
  missing_integrations: string[];
  blocked_on_integrations: string[];
  external_ref: ExternalRefResponse | null;
  source_integration: string | null;
  system_key: string | null;
  icon: string | null;
  icon_color: string | null;
  pause_reason: string | null;
  pending_approval: Record<string, unknown> | null;
  last_run_at: string | null;
  total_runs: number;
  successful_runs: number;
}

export interface TaskRunResponse {
  run_id: string;
  kind: "run" | "history";
  status: "success" | "failed" | "skipped" | "running" | null;
  trigger_type: string;
  started_at: string;
  duration_seconds: number | null;
  summary: string | null;
  error_message: string | null;
  log_text: string | null;
  conversation_id: string | null;
}

/** One entry of migrated.json: a task, its runs and the chat bound to it. */
export interface MigratedTask {
  task: TaskResponse;
  runs: { runs: TaskRunResponse[]; total: number };
  subtask_ids: string[];
  conversation_id: string | null;
}

export interface MigratedFile {
  users: Record<string, { tasks: MigratedTask[] }>;
}

export type ParityStatus = "same" | "improved" | "changed" | "lost";

export type SourceKind = "todo" | "workflow";

export interface ParityField {
  status: ParityStatus;
  old: unknown;
  new: unknown;
  note?: string;
}

export interface ParityRow {
  source_kind: SourceKind;
  source_id: string;
  task_id: string;
  user_id: string;
  status: ParityStatus;
  fields: Record<string, ParityField>;
  notes?: string[];
}

export interface ParityFile {
  totals_by_row: Record<ParityStatus, number>;
  decisions: Record<string, number>;
  drop_impact: {
    todos_in_a_project: number;
    todos_per_project: Record<string, number>;
    todos_with_user_labels: number;
    user_label_count: number;
    todos_per_label: Record<string, number>;
  };
  rows: ParityRow[];
}
