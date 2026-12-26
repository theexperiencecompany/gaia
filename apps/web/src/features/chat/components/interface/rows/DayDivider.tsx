import { Chip } from "@heroui/react";
import { formatDay } from "@shared/utils";

/** The day a run of chat rows happened on, between it and the day before. */
export function DayDivider({ at }: Readonly<{ at: Date }>) {
  return (
    <div className="flex justify-center py-8 select-none">
      <Chip size="lg" variant="soft">
        <Chip.Label>
          <time dateTime={at.toISOString()} suppressHydrationWarning>
            {formatDay(at, "fullDay")}
          </time>
        </Chip.Label>
      </Chip>
    </div>
  );
}
