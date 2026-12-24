import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const FOLLOWUP_ITEMS = [
  {
    id: "fq-1",
    company: "Acme Corp",
    contact: "Sarah M.",
    status: "Trial ends Friday · 6 days no contact",
    draft: "Draft: checking in before your trial wraps up...",
    urgent: true,
  },
  {
    id: "fq-2",
    company: "ByteScale",
    contact: "James T.",
    status: "9 days since demo · opened proposal 3×",
    draft: "Draft: following up on the proposal we sent...",
    urgent: false,
  },
  {
    id: "fq-3",
    company: "Momentum AI",
    contact: "Dev K.",
    status: "14 days no reply after pricing call",
    draft: "Draft: wanted to circle back on your Q2 timeline...",
    urgent: false,
  },
];

export default function FollowUpQueueCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center gap-2">
        {getToolCategoryIcon("gmail", {
          width: 16,
          height: 16,
          showBackground: false,
        })}
        <span className="text-2xs font-medium text-ink-muted">
          5 follow-ups queued
        </span>
      </div>
      <div className="space-y-2">
        {FOLLOWUP_ITEMS.map((item) => (
          <div
            key={item.id}
            className={surfaceVariants({ tone: "inset", size: "sm" })}
          >
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-ink">
                {item.company}: {item.contact}
              </span>
              {item.urgent && (
                <span className="rounded-full bg-danger-soft px-2 py-0.5 text-3xs text-danger">
                  Urgent
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-ink-faint">{item.status}</p>
            <p className="mt-1.5 text-xs italic text-ink-muted">{item.draft}</p>
          </div>
        ))}
      </div>
      <div className="mt-3 border-t border-line pt-3">
        <p className="text-2xs text-ink-faint">
          All drafts ready. Review and send in 1 click.
        </p>
      </div>
    </div>
  );
}
