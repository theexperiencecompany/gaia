import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const HANDLED_ITEMS = [
  {
    id: "pro-1",
    icon: "gmail",
    label: "Investor update drafted",
    detail: "2h saved",
    shortDetail: "2h",
  },
  {
    id: "pro-2",
    icon: "hubspot",
    label: "Acme follow-up queued: trial ends Friday",
    detail: "flagged",
    shortDetail: "flagged",
  },
  {
    id: "pro-3",
    icon: "slack",
    label: "47 Slack threads summarized",
    detail: "30min saved",
    shortDetail: "30min",
  },
  {
    id: "pro-4",
    icon: "googlesheets",
    label: "Pipeline report built from latest metrics",
    detail: "1.5h saved",
    shortDetail: "1.5h",
  },
];

export default function ProactiveCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-2xs font-medium text-ink-muted">
          Handled while you were focused
        </span>
        <span className="rounded-full bg-success-soft px-2 py-0.5 text-3xs font-medium text-success">
          ~4h<span className="hidden sm:inline"> saved today</span>
        </span>
      </div>
      <div className="space-y-2.5">
        {HANDLED_ITEMS.map((item) => (
          <div key={item.id} className="flex items-center gap-2.5 text-sm">
            <div className="flex h-4 w-4 shrink-0 items-center justify-center">
              {getToolCategoryIcon(item.icon, {
                width: 14,
                height: 14,
                showBackground: false,
              })}
            </div>
            <span className="flex-1 text-ink-body">{item.label}</span>
            <span className="text-2xs text-success">
              <span className="sm:hidden">{item.shortDetail}</span>
              <span className="hidden sm:inline">{item.detail}</span>
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
