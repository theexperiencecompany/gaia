import { Calendar03Icon } from "@icons";

import type { DueWords } from "@/features/tasks/model/askModel.types";
import { cn } from "@/lib/utils";

/** When an ask must be answered by, under its title. */
export function AskDue({ due }: { due: DueWords }) {
  return (
    <p
      className={cn(
        "flex items-center gap-2 text-sm",
        due.isPressing ? "text-warning" : "text-ink-muted",
      )}
    >
      <Calendar03Icon className="size-4" />
      {due.text}
    </p>
  );
}
