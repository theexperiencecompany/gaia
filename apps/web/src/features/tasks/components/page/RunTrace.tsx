import { AppIcon } from "@/features/tasks/components/AppIcon";
import type { TaskRun } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

/** What GAIA did in a run, one line for each thing, with the app it did it in. */
export function RunTrace({ trace }: Pick<TaskRun, "trace">) {
  return (
    <ol aria-label="What GAIA did" className="space-y-1.5">
      {trace.map((call) => (
        <li
          key={call.id}
          className={cn(
            "flex items-start gap-2.5 text-sm leading-5",
            call.hasFailed ? "text-danger" : "text-ink-muted",
          )}
        >
          <span className="flex h-5 shrink-0 items-center">
            <AppIcon id={call.app} size={14} />
          </span>
          {call.text}
        </li>
      ))}
    </ol>
  );
}
