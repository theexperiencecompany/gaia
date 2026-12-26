/**
 * Server payloads shaped by the generated API models, so a bot test feeds the
 * code under test exactly what the API sends.
 */
import type { TaskDetailResponse } from "@gaia/shared/api/generated";

export function serverTask(
  overrides: Partial<TaskDetailResponse> = {},
): TaskDetailResponse {
  return {
    apps: [],
    ask: null,
    assignee: "user",
    body: null,
    checklist: [],
    completed_at: null,
    conversation_id: null,
    created_at: "2026-11-01T09:00:00Z",
    delivery: null,
    delivery_channel: null,
    due_at: null,
    due_on: null,
    due_time: null,
    failure: null,
    flags: [],
    icon: null,
    icon_color: null,
    id: "t-1",
    is_published: false,
    is_reminder: false,
    is_repeating: false,
    latest_run: null,
    needs: null,
    notes: [],
    origin: "app",
    parent_id: null,
    parent_title: null,
    pause_reason: null,
    priority: "none",
    progress: { done: 0, total: 0 },
    reads_only_from_apps: false,
    related: [],
    run_count: 0,
    source_url: null,
    state: "open",
    subtasks: [],
    suggestion: null,
    title: "Buy milk",
    triggers: [],
    waiting_for: null,
    ...overrides,
  };
}

/** One GAIA does on a repeat, as /workflow lists it. */
export const serverWorkflow = (overrides: Partial<TaskDetailResponse> = {}) =>
  serverTask({
    id: "wf-1",
    title: "Morning brief",
    body: "Summarise my inbox",
    assignee: "gaia",
    state: "standing",
    is_repeating: true,
    ...overrides,
  });
