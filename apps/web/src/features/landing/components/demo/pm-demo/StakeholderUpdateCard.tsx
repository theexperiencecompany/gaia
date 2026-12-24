import {
  Alert01Icon,
  ArrowRight02Icon,
  CheckListIcon,
  CheckmarkCircle02Icon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

export default function StakeholderUpdateCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center gap-2">
        {getToolCategoryIcon("gmail", {
          width: 14,
          height: 14,
          showBackground: false,
        })}
        <span className="flex-1 text-sm font-medium text-ink">
          Weekly Stakeholder Update: Week of March 3
        </span>
        <span className="rounded-full bg-success-soft px-2 py-0.5 text-3xs font-medium text-success">
          Draft ready
        </span>
      </div>

      <div className={surfaceVariants({ tone: "inset", size: "sm" })}>
        <p className="flex items-center gap-1 text-xs font-medium text-ink">
          <CheckListIcon width={12} height={12} className="text-ink-muted" />
          This Week in Product
        </p>
        <p className="text-xs text-ink-muted mt-1">
          Sprint 24: 64% complete (14/22 tickets)
        </p>

        <p className="flex items-center gap-1 text-xs font-medium text-ink mt-2 mb-0.5">
          <CheckmarkCircle02Icon
            width={12}
            height={12}
            className="text-success"
          />
          Shipped:
        </p>
        <p className="text-xs text-ink-body">
          • Dark mode (v2.4.1): 3 weeks early
        </p>
        <p className="text-xs text-ink-body">
          • Search timeout fix: user-reported resolution
        </p>

        <p className="flex items-center gap-1 text-xs font-medium text-ink mt-2 mb-0.5">
          <ArrowRight02Icon width={12} height={12} className="text-ink-muted" />
          Next Week:
        </p>
        <p className="text-xs text-ink-body">
          • Mobile checkout (targeting Mar 14)
        </p>
        <p className="text-xs text-ink-body">• Auth refactor completion</p>

        <p className="flex items-center gap-1 text-xs font-medium text-ink mt-2 mb-0.5">
          <Alert01Icon width={12} height={12} className="text-danger" />
          Needs Decision:
        </p>
        <p className="text-xs text-ink-body">
          • Payment error UI spec: blocking mobile checkout
        </p>

        <p className="text-xs text-ink-muted mt-2">Next review: March 13</p>
      </div>

      <span className="mt-2 inline-block rounded-full bg-accent-soft px-2 py-0.5 text-3xs font-medium text-accent">
        Ready to send · 3 recipients
      </span>
    </div>
  );
}
