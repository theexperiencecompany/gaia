import { Spinner } from "@heroui/react";
import { Tick02Icon } from "@icons";

import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { useBeats } from "@/features/tasks/hooks/useBeats";
import { WORK } from "@/features/tasks/model/guideTasks";
import { cn } from "@/lib/utils";

const BEATS = [900, 1900, 2900];

/** What GAIA does with it, one thing ticked off after the other. */
export function DoesIt() {
  const done = useBeats(BEATS);
  return (
    <div className="flex items-start gap-4">
      <GaiaMark size={48} />
      <ul className="space-y-3 pt-2 text-lg leading-7">
        {WORK.map((step, at) => (
          <li
            key={step}
            className={cn(
              "flex items-center gap-3 transition-colors duration-300",
              at < done ? "text-ink" : "text-ink-faint",
            )}
          >
            <span className="flex size-6 shrink-0 items-center justify-center">
              {at < done && <Tick02Icon className="size-6 text-success" />}
              {at === done && <Spinner size="sm" />}
            </span>
            {step}
          </li>
        ))}
      </ul>
    </div>
  );
}
