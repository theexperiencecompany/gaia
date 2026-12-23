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
          now.isPaused ? "text-amber-400" : "text-zinc-300",
        )}
      >
        {now.text}
      </p>
      {now.detail && <p className="truncate text-zinc-500">{now.detail}</p>}
    </div>
  );
}
