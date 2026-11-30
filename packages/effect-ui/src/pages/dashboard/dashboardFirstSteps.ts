import type { View } from "@effect/ui";
import type { DashboardH } from "./dashboard.types";
import { DashboardMessage } from "./dashboard.types";
import { BaseCard } from "./dashboardCards";
import { glyph } from "./dashboardUi";

// ---------------------------------------------------------------------------
// First steps
// ---------------------------------------------------------------------------

const FIRST_STEP_DEFINITIONS = {
  say_hi: {
    label: "Say hi",
    description: "See what GAIA can do for you",
    icon: "BubbleChat",
  },
  connect_integration: {
    label: "Connect an integration",
    description: "Add Gmail, Calendar or Notion",
    icon: "Puzzle",
  },
  link_platform: {
    label: "Link a messaging app",
    description: "Chat from WhatsApp or Slack",
    icon: "SmartPhone01",
  },
  create_workflow: {
    label: "Create a workflow",
    description: "Put a weekly chore on autopilot",
    icon: "WorkflowSquare05",
  },
} as const;

const FIRST_STEP_HREF: Record<string, string> = {
  say_hi: "/c",
  connect_integration: "/integrations",
  link_platform: "/settings/linked-accounts",
  create_workflow: "/workflows",
};

const FirstStepRow = (
  h: DashboardH,
  step: { readonly key: string; readonly done: boolean },
) => {
  const definition =
    FIRST_STEP_DEFINITIONS[step.key as keyof typeof FIRST_STEP_DEFINITIONS] ??
    FIRST_STEP_DEFINITIONS.say_hi;
  const iconName = step.done ? "CheckmarkCircle02" : definition.icon;

  return h.button
    .key(step.key)
    .attr("type", "button")
    .class(
      "flex w-full min-w-0 cursor-pointer items-start gap-2.5 rounded-3xl bg-zinc-800/50 p-3 text-left transition-colors duration-200 hover:bg-zinc-700/50 focus-visible:bg-white/5 focus-visible:outline-none active:scale-[0.99]",
    )
    .on("click", () => {
      const href = FIRST_STEP_HREF[step.key];
      if (href !== undefined && typeof window !== "undefined") {
        window.location.assign(href);
      }
      return DashboardMessage.Opened();
    })
    .children(
      glyph(
        h,
        iconName,
        `mt-0.5 size-4 shrink-0 ${
          step.done ? "text-success" : "text-zinc-400"
        }`,
      ),
      h.span
        .class("flex min-w-0 flex-col")
        .children(
          h.span
            .class(
              `truncate text-sm font-medium ${
                step.done ? "text-zinc-400" : "text-zinc-200"
              }`,
            )
            .children(definition.label),
          h.span
            .class("truncate text-xs text-zinc-500")
            .children(definition.description),
        ),
    );
};

export const FirstStepsCard = (
  h: DashboardH,
  steps: readonly { readonly key: string; readonly done: boolean }[],
): View.Content<typeof DashboardMessage.Type, never> | null => {
  if (!steps.some((step) => !step.done)) return null;

  return BaseCard(h, {
    title: "First steps",
    icon: "Rocket01",
    children: h.div
      .class("space-y-2 p-4")
      .children(steps.map((step) => FirstStepRow(h, step))),
  });
};
