"use client";

import { Cancel01Icon } from "@icons";
import { FIXED_LOCALE, formatTimeRange } from "@shared/utils";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { SelectedCalendarEventData } from "@/features/chat/hooks/useCalendarEventSelection";

interface SelectedCalendarEventIndicatorProps {
  event: SelectedCalendarEventData | null;
  onRemove?: () => void;
}

const formatEventTime = (
  start: SelectedCalendarEventData["start"],
  end: SelectedCalendarEventData["end"],
  isAllDay?: boolean,
): string => {
  if (isAllDay && start.date) {
    return start.date;
  }

  if (start.dateTime && end.dateTime) {
    const startDate = new Date(start.dateTime);
    const endDate = new Date(end.dateTime);

    return formatTimeRange(startDate, endDate, FIXED_LOCALE);
  }

  return "Time not specified";
};

export default function SelectedCalendarEventIndicator({
  event,
  onRemove,
}: Readonly<SelectedCalendarEventIndicatorProps>) {
  if (!event) {
    return null;
  }

  const timeDisplay = formatEventTime(
    event.start,
    event.end,
    event.isAllDay ?? undefined,
  );
  const backgroundColor = event.backgroundColor || "var(--color-accent)";

  return (
    <AnimatePresence>
      <m.div
        initial={{ opacity: 0, scale: 0.9, y: 10 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{
          type: "spring",
          damping: 20,
          stiffness: 300,
        }}
        className="relative mx-3 mt-2 mb-1 flex w-fit max-w-lg items-center gap-2 overflow-hidden rounded-xl px-2 py-2"
      >
        <div
          className="absolute inset-y-0 left-0 w-1 bg-picked"
          style={{ "--picked": backgroundColor }}
        />
        <div
          className="absolute inset-0 rounded-xl opacity-20 bg-picked"
          style={{ "--picked": backgroundColor }}
        />
        <div className="relative z-1 flex min-w-0 flex-1 items-center gap-2 pl-1">
          <div className="flex min-w-0 flex-col">
            <span className="truncate text-sm font-light text-ink">
              {event.summary}
            </span>
            <div className="flex items-center gap-1.5">
              <span className="truncate text-xs text-ink-muted">
                {timeDisplay}
              </span>
            </div>
          </div>
        </div>
        {onRemove && (
          <m.button
            onClick={onRemove}
            whileHover={{ scale: 1.1 }}
            whileTap={{ scale: 0.9 }}
            className="relative z-1 flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-control-hover hover:text-ink"
          >
            <Cancel01Icon size={15} />
          </m.button>
        )}
      </m.div>
    </AnimatePresence>
  );
}
