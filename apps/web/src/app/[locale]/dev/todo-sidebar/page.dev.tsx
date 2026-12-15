"use client";

import type { TriggerSubscriptionView } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TodoSidebar } from "@/components/layout/sidebar/right-variants/TodoSidebar";
import { Priority, type Todo } from "@/types/features/todoTypes";

const NOW = "2026-12-02T06:00:00Z";
// The app's right sidebar width.
const SIDEBAR_WIDTH_PX = 380;

const watch = (
  id: string,
  triggerName: string,
  condition: string,
  skippedCount: number,
): TriggerSubscriptionView => ({
  id,
  trigger_name: triggerName,
  account_id: null,
  action: "execute",
  composio_trigger_ids: [],
  conditions: [],
  cooldown_seconds: 900,
  expires_at: null,
  fire_count: 0,
  max_fires: null,
  repeat_cooldown: null,
  created_at: NOW,
  match: "all",
  resolution: "account",
  status: "active",
  trigger_data: {},
  gate: {
    kind: "authored",
    author: "gaia",
    condition,
    display_condition: condition,
    enabled: true,
    enforced: true,
    recent_skips: [],
    skipped_count: skippedCount,
  },
});

const TODO: Todo = {
  id: "dev-todo",
  user_id: "dev-user",
  title: "Sam Lee · Guest post pricing",
  description:
    "Follow up on Sam's question about accepting $150 for a permanent guest post link.",
  labels: ["outreach", "pricing"],
  due_date: null,
  due_date_timezone: null,
  priority: Priority.MEDIUM,
  project_id: "inbox",
  completed: false,
  completed_at: null,
  delivery: "now",
  subtasks: [],
  workflow_id: null,
  vfs_path: "/todos/dev-todo/canvas.md",
  scheduled_at: null,
  recurrence: null,
  expires_at: null,
  references: [],
  workflow_categories: [],
  trigger_subscriptions: [
    watch(
      "watch-1",
      "gmail_new_message",
      "A new message in this thread changes whether Sam is awaiting Jordan's decision or has been answered.",
      3,
    ),
    watch(
      "watch-2",
      "gmail_email_sent",
      "jordan sends a reply in this thread that may resolve Sam's pricing question.",
      0,
    ),
  ],
  gaia_retry_count: 0,
  external_ref: null,
  pending_approval: null,
  parent_todo_id: null,
  reads_only_from_apps: false,
  sub_todo_count: 0,
  created_at: NOW,
  updated_at: NOW,
};

/** The todo sidebar on a tracked todo with two gated watches, for reviewing its layout. */
const FIXTURE_QUERY_CLIENT = new QueryClient();
FIXTURE_QUERY_CLIENT.setQueryData(
  ["triggerSchemas"],
  [
    { slug: "gmail_new_message", name: "New Gmail Message" },
    { slug: "gmail_email_sent", name: "Email Sent" },
  ],
);

export default function TodoSidebarDevPage() {
  return (
    <QueryClientProvider client={FIXTURE_QUERY_CLIENT}>
      <div className="flex min-h-screen justify-end">
        {/* Sized inline: generate-area-css lists no *.dev.tsx page, so its own utilities never compile. */}
        <div style={{ width: SIDEBAR_WIDTH_PX, height: "100vh" }}>
          <TodoSidebar
            todo={TODO}
            onUpdate={() => undefined}
            onDelete={() => undefined}
            projects={[]}
          />
        </div>
      </div>
    </QueryClientProvider>
  );
}
