import {
  Calendar03Icon,
  CheckmarkCircle02Icon,
  Loading03Icon,
  Target02Icon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const COMPLETED_ITEMS = [
  "Homepage and hero section: dev complete, QA passed",
  "6 inner pages responsive across all breakpoints",
  "Performance: Lighthouse score 94 (was 71)",
];

const IN_PROGRESS_ITEMS = [
  "Contact and blog sections (80% complete)",
  "CMS integration with existing content",
];

const NEXT_WEEK_ITEMS = [
  "Final dev handoff and client staging review",
  "UAT with TechCorp team (Thursday)",
];

export default function ClientReportCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="flex items-center gap-2">
        {getToolCategoryIcon("gmail", {
          width: 14,
          height: 14,
          showBackground: false,
        })}
        <span className="flex-1 text-sm font-medium text-ink">
          Weekly Status Report: TechCorp
        </span>
        <span className="rounded-full bg-success-soft px-1.5 py-0.5 text-3xs text-success">
          Draft ready
        </span>
      </div>

      <div
        className={surfaceVariants({
          tone: "inset",
          size: "sm",
          className: "mt-3",
        })}
      >
        <p className="mb-2 text-xs text-ink-muted">
          Project: Website Redesign, Phase 2
          <br />
          Week ending: March 6, 2026
        </p>

        <p className="mb-0.5 mt-2 flex items-center gap-1 text-xs font-medium text-ink">
          <CheckmarkCircle02Icon
            width={12}
            height={12}
            className="text-success"
          />
          Completed this week:
        </p>
        {COMPLETED_ITEMS.map((item) => (
          <p key={item} className="text-xs text-ink-muted">
            • {item}
          </p>
        ))}

        <p className="mb-0.5 mt-2 flex items-center gap-1 text-xs font-medium text-ink">
          <Loading03Icon width={12} height={12} className="text-warning" />
          In Progress:
        </p>
        {IN_PROGRESS_ITEMS.map((item) => (
          <p key={item} className="text-xs text-ink-muted">
            • {item}
          </p>
        ))}

        <p className="mb-0.5 mt-2 flex items-center gap-1 text-xs font-medium text-ink">
          <Calendar03Icon width={12} height={12} className="text-ink-muted" />
          Next Week:
        </p>
        {NEXT_WEEK_ITEMS.map((item) => (
          <p key={item} className="text-xs text-ink-muted">
            • {item}
          </p>
        ))}

        <p className="mb-0.5 mt-2 flex items-center gap-1 text-xs font-medium text-ink">
          <Target02Icon width={12} height={12} className="text-ink-muted" />
          Timeline:
        </p>
        <p className="text-xs text-success">On track: launch target March 22</p>
      </div>

      <div className="mt-3 flex items-center gap-2">
        <span className="rounded-full bg-accent-soft px-2 py-0.5 text-3xs text-accent">
          cc: project@techcorp.com
        </span>
      </div>
    </div>
  );
}
