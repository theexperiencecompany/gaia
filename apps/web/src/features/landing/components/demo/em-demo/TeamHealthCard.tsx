import { Alert01Icon, ArrowUp02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const METRICS = [
  {
    id: "m-1",
    label: "Sprint velocity",
    value: "87%",
    valueClass: "text-xl font-semibold text-ink-strong",
    trendUp: true,
    trend: "from 79%",
    trendClass: "text-3xs text-success",
  },
  {
    id: "m-2",
    label: "PR cycle time",
    value: "18.4h",
    valueClass: "text-xl font-semibold text-ink-strong",
    trendUp: true,
    trend: "from 12h",
    trendClass: "text-3xs text-danger",
  },
  {
    id: "m-3",
    label: "Completion rate",
    value: "64%",
    valueClass: "text-xl font-semibold text-ink-strong",
    trendUp: false,
    trend: "on track",
    trendClass: "text-3xs text-success",
  },
];

const TEAM_MEMBERS = [
  {
    id: "t-1",
    name: "Alex M.",
    dotClass: "bg-success",
    status: "4 tickets done · 1 PR in review · no blockers",
  },
  {
    id: "t-2",
    name: "Sarah K.",
    dotClass: "bg-warning",
    status: "2 tickets done · PR #214 awaiting review (4d)",
  },
  {
    id: "t-3",
    name: "Maya R.",
    dotClass: "bg-warning",
    status: "Blocked on API schema decision (ENG-407)",
  },
  {
    id: "t-4",
    name: "James T.",
    dotClass: "bg-success",
    status: "3 tickets done · led incident response",
  },
  {
    id: "t-5",
    name: "Dev K.",
    dotClass: "bg-danger",
    status: "OOO until Thursday · ENG-412 unassigned",
  },
];

export default function TeamHealthCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center gap-2">
        {getToolCategoryIcon("linear", {
          width: 14,
          height: 14,
          showBackground: false,
        })}
        <span className="text-sm font-medium text-ink">
          Team Health: Sprint 24, Day 6
        </span>
      </div>

      <div className="flex gap-2">
        {METRICS.map((metric) => (
          <div
            key={metric.id}
            className="flex flex-1 flex-col items-center rounded-lg bg-inset p-2 text-center"
          >
            <p className="text-3xs text-ink-faint mb-0.5">{metric.label}</p>
            <p className={metric.valueClass}>{metric.value}</p>
            <p
              className={`${metric.trendClass} flex items-center justify-center gap-0.5`}
            >
              {metric.trendUp && <ArrowUp02Icon width={10} height={10} />}
              {metric.trend}
            </p>
          </div>
        ))}
      </div>

      <div className="mt-3">
        <p className="mb-1 text-3xs font-medium uppercase tracking-wide text-ink-faint">
          Team status
        </p>
        <div className={surfaceVariants({ tone: "inset", size: "sm" })}>
          {TEAM_MEMBERS.map((member) => (
            <div
              key={member.id}
              className="flex items-center gap-2.5 py-1.5 border-b border-line-strong last:border-0"
            >
              <div
                className={`h-2 w-2 rounded-full shrink-0 ${member.dotClass}`}
              />
              <span className="text-xs font-medium text-ink w-16 shrink-0">
                {member.name}
              </span>
              <span className="text-xs text-ink-muted flex-1">
                {member.status}
              </span>
            </div>
          ))}
        </div>
      </div>

      <div className="mt-2 pt-2 border-t border-line">
        <p className="flex items-center gap-1 text-2xs text-warning">
          <Alert01Icon width={12} height={12} />
          PR cycle time up 53%, likely PR #214 bottleneck
        </p>
      </div>
    </div>
  );
}
