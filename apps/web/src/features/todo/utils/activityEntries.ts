import type {
  TodoActivityEntry,
  TodoActivityEvent,
} from "@shared/api/generated";
import { format } from "date-fns";

/** The label each recorded event shows under in a todo's activity: a control's name, never a sentence. */
const ACTIVITY_EVENT_LABELS: Record<TodoActivityEvent, string> = {
  created: "Created",
  scheduled: "Scheduled",
  schedule_cleared: "Schedule cleared",
  recurrence_changed: "Repeat changed",
  delivery_changed: "Delivery changed",
  expiry_changed: "Expiry changed",
  due_date_changed: "Due date changed",
  watch_added: "Watch added",
  watch_removed: "Watch removed",
  watch_paused: "Watch paused",
  watch_resumed: "Watch resumed",
  trigger_fired: "Watch fired",
  trigger_action_failed: "Watch action failed",
  sub_todo_completed: "Sub-todo done",
  run_started: "Run started",
  run_finished: "Run finished",
  run_failed: "Run failed",
  run_skipped: "Run skipped",
  run_cancelled: "Run stopped",
  retry_scheduled: "Retry scheduled",
  marked_failed: "Marked failed",
  occurrence_given_up: "Run given up",
  approval_granted: "Approved",
  approval_denied: "Declined",
  maintenance: "Checked in",
  waiting_changed: "Waiting changed",
  open_state_repaired: "Parked",
  sandbox_event: "Sandbox event",
  completed: "Done",
  reopened: "Reopened",
};

/** Render a todo's activity entries as the markdown its viewer shows, one line per entry, newest last. */
export function activityMarkdown(entries: TodoActivityEntry[]): string {
  return entries.map(entryLine).join("\n");
}

function entryLine(entry: TodoActivityEntry): string {
  if (!entry.event || !entry.at) return `- ${entry.text ?? ""}`;
  const label = ACTIVITY_EVENT_LABELS[entry.event];
  const when = format(new Date(entry.at), "MMM d, h:mm a");
  const facts = Object.entries(entry.facts ?? {}).map(
    ([key, value]) => `\`${key}\` ${value}`,
  );
  const detail = entry.text ? [entry.text] : facts;
  return [`- **${label}** · ${when}`, ...detail].join(" · ");
}
