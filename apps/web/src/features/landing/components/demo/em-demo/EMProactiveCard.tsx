import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const HANDLED_ITEMS = [
  {
    id: "em-1",
    icon: "github",
    label: "2 PRs flagged: PR #214 stale for 4 days",
    detail: "flagged",
    detailClass: "text-danger",
  },
  {
    id: "em-2",
    icon: "linear",
    label: "Sprint velocity report compiled for retro",
    detail: "1.5h saved",
    detailClass: "text-success",
  },
  {
    id: "em-3",
    icon: "slack",
    label: "Cross-team dependency escalated to #platform",
    detail: "done",
    detailClass: "text-ink-faint",
  },
  {
    id: "em-4",
    icon: "sentry",
    label: "P2 error grouped with past incidents: triaged",
    detail: "done",
    detailClass: "text-ink-faint",
  },
];

export default function EMProactiveCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-2xs font-medium text-ink-muted">
          Handled while you were in 1:1s
        </span>
        <span className="rounded-full bg-success-soft px-2 py-0.5 text-3xs font-medium text-success">
          ~4h saved today
        </span>
      </div>
      <div className="space-y-2.5">
        {HANDLED_ITEMS.map((item) => {
          const iconElement = getToolCategoryIcon(item.icon, {
            width: 14,
            height: 14,
            showBackground: false,
          });
          return (
            <div key={item.id} className="flex items-center gap-2.5 text-sm">
              <div className="flex h-4 w-4 shrink-0 items-center justify-center">
                {iconElement ?? (
                  <div className="h-3 w-3 rounded-full bg-danger" />
                )}
              </div>
              <span className="flex-1 text-ink-body">{item.label}</span>
              <span className={`text-2xs ${item.detailClass}`}>
                {item.detail}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
