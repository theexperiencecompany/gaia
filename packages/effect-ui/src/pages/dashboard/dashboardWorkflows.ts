import type { DashboardH } from "./dashboard.types";
import { DashboardMessage } from "./dashboard.types";
import { BaseCard } from "./dashboardCards";
import type { Workflow } from "./dashboardData";
import { WorkflowCategoryIcons } from "./dashboardTodos";

// ---------------------------------------------------------------------------
// Workflows
// ---------------------------------------------------------------------------

const WorkflowRow = (h: DashboardH, workflow: Workflow) =>
  h.button
    .key(workflow.id)
    .attr("type", "button")
    .class(
      "flex w-full cursor-pointer items-center gap-3 rounded-2xl bg-zinc-800/50 p-3 text-left transition-colors hover:bg-zinc-700/50",
    )
    .on("click", () => {
      if (typeof window !== "undefined") {
        window.location.assign(
          `/workflows?id=${encodeURIComponent(workflow.id)}`,
        );
      }
      return DashboardMessage.Opened();
    })
    .children(
      h.div
        .class("relative flex h-10 shrink-0 items-center justify-center")
        .children(
          WorkflowCategoryIcons(
            h,
            (workflow.steps ?? []).map((step) => step.category),
            24,
            4,
            "workflow",
          ),
        ),
      h.div
        .class("min-w-0 flex-1")
        .children(
          h.h3
            .class("font-medium text-white line-clamp-1")
            .children(workflow.title),
          workflow.description !== null &&
            workflow.description !== undefined &&
            workflow.description !== ""
            ? h.p
                .class("mt-0.5 text-xs text-zinc-400 line-clamp-1")
                .children(workflow.description)
            : null,
        ),
    );

export const WorkflowsCard = (h: DashboardH, workflows: readonly Workflow[]) =>
  BaseCard(h, {
    title: "Workflows",
    icon: "WorkflowSquare05",
    isEmpty: workflows.length === 0,
    emptyMessage: "No workflows created yet",
    hasMenu: true,
    children: h.div
      .class("space-y-2 p-4")
      .children(
        workflows.slice(0, 5).map((workflow) => WorkflowRow(h, workflow)),
      ),
  });
