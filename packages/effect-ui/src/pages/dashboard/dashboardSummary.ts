import type { DashboardH } from "./dashboard.types";
import { glyph } from "./dashboardUi";

// ---------------------------------------------------------------------------
// The greeting summary
// ---------------------------------------------------------------------------

interface SummarySection {
  readonly key: string;
  readonly glyphName: string;
  readonly iconClass: string;
  readonly count: number;
  readonly label: string;
}

export const buildSections = (counts: {
  readonly todaysMeetings: number;
  readonly tasksDue: number;
  readonly overdueTodosCount: number;
  readonly unreadEmailsCount: number;
  readonly activeWorkflows: number;
}): readonly SummarySection[] => {
  const sections: SummarySection[] = [];
  if (counts.todaysMeetings > 0) {
    sections.push({
      key: "meetings",
      glyphName: "Calendar03",
      iconClass: "w-7 h-7 text-blue-400",
      count: counts.todaysMeetings,
      label: counts.todaysMeetings === 1 ? "meeting" : "meetings",
    });
  }
  if (counts.tasksDue > 0) {
    sections.push({
      key: "tasks",
      glyphName: "CheckmarkCircle02",
      iconClass: "w-7 h-7 text-emerald-400",
      count: counts.tasksDue,
      label: counts.tasksDue === 1 ? "task due" : "tasks due",
    });
  }
  if (counts.overdueTodosCount > 0) {
    sections.push({
      key: "overdue",
      glyphName: "Alert01",
      iconClass: "w-7 h-7 text-red-500",
      count: counts.overdueTodosCount,
      label: counts.overdueTodosCount === 1 ? "overdue task" : "overdue tasks",
    });
  }
  if (counts.unreadEmailsCount > 0) {
    sections.push({
      key: "emails",
      glyphName: "Mail01",
      iconClass: "w-7 h-7 text-sky-400",
      count: counts.unreadEmailsCount,
      label: counts.unreadEmailsCount === 1 ? "unread email" : "unread emails",
    });
  }
  if (counts.activeWorkflows > 0) {
    sections.push({
      key: "workflows",
      glyphName: "Zap",
      iconClass: "w-7 h-7 text-amber-500",
      count: counts.activeWorkflows,
      label: counts.activeWorkflows === 1 ? "workflow" : "workflows",
    });
  }
  return sections;
};

const SummaryItem = (h: DashboardH, section: SummarySection) =>
  h.span
    .class("inline-flex items-center gap-1.5")
    .children(
      glyph(h, section.glyphName, section.iconClass),
      h.span.class("font-medium text-white").children(String(section.count)),
      h.span().children(section.label),
    );

export const DashboardSummary = (
  h: DashboardH,
  sections: readonly SummarySection[],
  hasTodayItems: boolean,
) => {
  const firstLineSections = sections.slice(0, 2);
  const secondLineSections = sections.slice(2);

  return h.div.class("flex flex-col gap-1").children(
    h.div
      .class(
        "flex flex-wrap items-center gap-x-1.5 gap-y-2 text-3xl text-zinc-500",
      )
      .children(
        h.span().children("You have"),
        firstLineSections.map((section, index) =>
          h.span
            .key(section.key)
            .children(
              SummaryItem(h, section),
              index < firstLineSections.length - 1
                ? h.span().children(",")
                : null,
              index === firstLineSections.length - 1 &&
                secondLineSections.length === 0 &&
                hasTodayItems
                ? h.span().children(" today")
                : null,
              index === firstLineSections.length - 1 &&
                secondLineSections.length === 0 &&
                !hasTodayItems
                ? h.span().children(".")
                : null,
              index === firstLineSections.length - 1 &&
                secondLineSections.length > 0
                ? h.span().children(",")
                : null,
            ),
        ),
      ),
    secondLineSections.length > 0
      ? h.div
          .class(
            "flex flex-wrap items-center gap-x-1.5 gap-y-2 text-3xl text-zinc-500",
          )
          .children(
            secondLineSections.map((section, index) =>
              h.span
                .key(section.key)
                .children(
                  SummaryItem(h, section),
                  index < secondLineSections.length - 1
                    ? h.span().children(",")
                    : null,
                  index === secondLineSections.length - 2
                    ? h.span().children(" and")
                    : null,
                  index === secondLineSections.length - 1 && hasTodayItems
                    ? h.span().children(" today.")
                    : null,
                  index === secondLineSections.length - 1 && !hasTodayItems
                    ? h.span().children(".")
                    : null,
                ),
            ),
          )
      : null,
  );
};
