import { Chip } from "@heroui/react";
import { ViewIcon, ViewOffSlashIcon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { isTooDark } from "@/features/calendar/utils/calendarUtils";
import type {
  CalendarChipProps,
  CalendarSelectorProps,
} from "@/types/features/calendarTypes";

function CalendarChip({
  calendar,
  selected,
  onSelect,
}: Readonly<CalendarChipProps>) {
  const baseColor = calendar.backgroundColor || "var(--color-accent)";
  const computedColor = isTooDark(baseColor)
    ? "var(--color-ink-strong)"
    : baseColor;
  // const contrastingTextColor = getContrastingColor(computedColor);

  return (
    <button
      type="button"
      className="relative min-w-full cursor-pointer rounded-lg px-2 text-left transition hover:bg-tint"
      aria-label={`Toggle calendar ${calendar.summary ?? ""}`}
      onClick={() => onSelect(calendar.id)}
    >
      <Chip
        className={toneVariants({ tone: selected ? "body" : "ghost" })}
        variant="tertiary"
      >
        <div
          className="mr-2 aspect-square min-h-3 min-w-3 rounded-full bg-picked"
          style={{ "--picked": computedColor }}
        />
        <Chip.Label>
          <div className="text-sm truncate max-w-[calc(var(--sidebar-width)-90px)] w-[calc(var(--sidebar-width)-90px)]">
            {calendar.summary}
          </div>
        </Chip.Label>
        {selected ? (
          <ViewIcon className="mr-1" width={17} height={17} />
        ) : (
          <ViewOffSlashIcon className="mr-1" width={17} height={17} />
        )}
      </Chip>
    </button>
  );
}

export default function CalendarSelector({
  calendars,
  selectedCalendars,
  onCalendarSelect,
}: Readonly<CalendarSelectorProps>) {
  const selectedCalendarSet = new Set(selectedCalendars);

  return (
    <div className={`relative flex flex-col justify-center gap-1`}>
      {calendars && calendars.length > 0 ? (
        calendars
          .toSorted((a, b) => (a.summary ?? "").localeCompare(b.summary ?? ""))
          .map((calendar) => (
            <CalendarChip
              key={calendar.id}
              calendar={calendar}
              selected={selectedCalendarSet.has(calendar.id)}
              onSelect={onCalendarSelect}
            />
          ))
      ) : (
        <div className="p-3 text-sm text-ink-muted">You have no Calendars</div>
      )}
    </div>
  );
}
