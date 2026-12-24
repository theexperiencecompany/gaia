import { nowOf } from "@/features/tasks/model/statusModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

/** Where a GAIA task stands, beside the icon that shows the same. */
export default function TaskNow({ task }: { task: Task }) {
  const now = nowOf(task);
  if (!now) return null;
  return (
    <div className="min-w-0 text-[13px] leading-5">
      <p
        title={now.text}
        className={cn(
          now.detail ? "truncate" : "line-clamp-2",
          now.isPaused ? "text-warning" : "text-ink-body",
        )}
      >
        {now.text}
      </p>
      {now.detail && <p className="truncate text-ink-faint">{now.detail}</p>}
    </div>
  );
}
