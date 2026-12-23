import type { TaskTemplateResponse } from "@shared/api/generated";

/** A template as the API sends one; each test sets only what it is about. */
export function template(
  overrides: Partial<TaskTemplateResponse> = {},
): TaskTemplateResponse {
  return {
    id: "6812f0b3c9a14e2b7d5a9c01",
    slug: "rent-reminder",
    title: "Rent Reminder",
    summary: "A heads-up three days before month-end, so rent is never late.",
    body: "Three days before the month ends, remind me to pay the rent.",
    icon: null,
    icon_color: null,
    trigger: { kind: "schedule", cron: "0 9 28 * *", trigger_name: null },
    delivery: "now",
    categories: ["featured"],
    is_featured: true,
    apps: [],
    author: null,
    published_at: "2026-11-01T09:00:00Z",
    ...overrides,
  };
}
