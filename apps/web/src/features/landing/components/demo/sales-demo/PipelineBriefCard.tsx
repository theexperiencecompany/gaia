import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const DEAL_ITEMS = [
  {
    id: "pb-1",
    company: "Acme Corp",
    value: "$48,000",
    sub: "Trial ends Friday · No onboarding booked",
    info: "Last contact: 6 days ago",
    infoColor: "text-ink-faint",
    urgent: true,
  },
  {
    id: "pb-2",
    company: "ByteScale",
    value: "$22,000",
    sub: "Went silent after demo · 9 days no reply",
    info: "Champion is still engaged on LinkedIn",
    infoColor: "text-ink-faint",
    urgent: false,
  },
  {
    id: "pb-3",
    company: "DataFlow",
    value: "$91,000",
    sub: "New champion introduced last week",
    info: "Action: re-engage with new contact",
    infoColor: "text-accent",
    urgent: false,
  },
];

export default function PipelineBriefCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-1 flex items-center gap-2">
        {getToolCategoryIcon("hubspot", {
          width: 16,
          height: 16,
          showBackground: false,
        })}
        <span className="text-2xs font-medium text-ink-muted">
          Today's pipeline: Thursday, March 6
        </span>
      </div>
      <p className="mb-3 text-2xs text-ink-faint">
        3 deals need your attention
      </p>
      <div className="space-y-2">
        {DEAL_ITEMS.map((item) => (
          <div
            key={item.id}
            className={surfaceVariants({ tone: "inset", size: "sm" })}
          >
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-ink">
                {item.company}: {item.value}
              </span>
              {item.urgent && (
                <span className="rounded-full bg-danger-soft px-2 py-0.5 text-3xs text-danger">
                  Urgent
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-ink-muted">{item.sub}</p>
            <p className={`mt-1 text-xs ${item.infoColor}`}>{item.info}</p>
          </div>
        ))}
      </div>
      <div className="mt-3 border-t border-line pt-3">
        <p className="text-2xs text-ink-faint">
          2 calls today at 11am + 3pm · 1 proposal due by EOD
        </p>
      </div>
    </div>
  );
}
