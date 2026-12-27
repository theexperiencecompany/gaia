import { AlertCircleIcon, Calendar03Icon } from "@icons";

import type { AskNotice } from "@/features/tasks/model/askModel.types";
import { cn } from "@/lib/utils";

const ICONS = { problem: AlertCircleIcon, due: Calendar03Icon };

/** What to know of an ask before anything else, under its title: what went wrong with it, and when it is due. */
export function AskNotices({ notices }: { notices: AskNotice[] }) {
  return notices.map(({ kind, text, isPressing }) => {
    const Icon = ICONS[kind];
    return (
      <p
        key={kind}
        role={kind === "problem" ? "alert" : undefined}
        className={cn(
          "flex items-start gap-2 text-sm leading-5",
          isPressing ? "text-warning" : "text-ink-muted",
        )}
      >
        <Icon className="mt-0.5 size-4 shrink-0" />
        <span className="min-w-0 wrap-anywhere">{text}</span>
      </p>
    );
  });
}
