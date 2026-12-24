"use client";

import { DateField, InputGroup } from "@heroui/react";
import { parseDate, today } from "@internationalized/date";
import { toneVariants } from "@shared/cards/tone";
import { addDays, format } from "date-fns";
import { inputVariants } from "@/components/shared/controlVariants";
import { EDITOR_FIELD } from "@/features/tasks/components/editorField";
import PickMenu from "@/features/tasks/components/PickMenu";
import Segmented from "@/features/tasks/components/Segmented";
import { Field } from "@/features/tasks/components/WhenParts";
import type { TaskEnds } from "@/features/tasks/model/taskModel.types";
import { getUserHomeTimezone } from "@/lib/timezone";

type EndMode = "never" | "runs" | "date";

const END_MODES: { key: EndMode; label: string }[] = [
  { key: "never", label: "Never" },
  { key: "runs", label: "After" },
  { key: "date", label: "On" },
];

const HEADED_END_MODES: { key: EndMode; label: string }[] = [
  { key: "never", label: "Never" },
  { key: "runs", label: "After runs" },
  { key: "date", label: "On a date" },
];

/** A watch's ends in its own words: it usually ends the first time it tells you. */
type WatchEndMode = "told" | "several" | "date" | "never";

const WATCH_END_MODES: { id: WatchEndMode; label: string }[] = [
  { id: "told", label: "After it tells you" },
  { id: "several", label: "After several" },
  { id: "date", label: "On a date" },
  { id: "never", label: "Never" },
];

/** What a limit counts: a repeat's runs, or the times a watch tells you. */
type Unit = "runs" | "alerts";

const COUNTED: Record<
  Unit,
  { label: string; one: string; many: string; first: number }
> = {
  runs: { label: "Runs", one: "run", many: "runs", first: 10 },
  // One alert is "After it tells you", so "After several" starts at 3.
  alerts: { label: "Alerts", one: "alert", many: "alerts", first: 3 },
};

/** Where a newly chosen date limit starts: a month from today. */
const FIRST_DATE_DAYS = 30;

function modeOf(ends?: TaskEnds): EndMode {
  if (ends?.afterRuns) return "runs";
  return ends?.onDate ? "date" : "never";
}

function watchModeOf(ends?: TaskEnds): WatchEndMode {
  if (ends?.afterRuns) return ends.afterRuns === 1 ? "told" : "several";
  return ends?.onDate ? "date" : "never";
}

/**
 * When a repeating task or a watch stops on its own: never, after a number of
 * runs or alerts (max_occurrences) or on a date (stop_after). One, never both.
 */
export default function WhenEnds({
  ends,
  onChange,
  unit = "runs",
  isHeaded = false,
}: {
  ends?: TaskEnds;
  onChange: (ends?: TaskEnds) => void;
  unit?: Unit;
  /** Something above it already says what it sets, so the choice takes the full width. */
  isHeaded?: boolean;
}) {
  const mode = modeOf(ends);
  const counted = COUNTED[unit];
  const choose = (next: EndMode) => {
    if (next === "never") onChange(undefined);
    if (next === "runs") onChange({ afterRuns: counted.first });
    if (next === "date")
      onChange({
        onDate: format(addDays(new Date(), FIRST_DATE_DAYS), "yyyy-MM-dd"),
      });
  };
  const isWatch = unit === "alerts";
  const watchMode = watchModeOf(ends);
  const chooseForWatch = (next: WatchEndMode) => {
    if (next === "told") onChange({ afterRuns: 1 });
    else choose(next === "several" ? "runs" : next);
  };
  const showsCount = isWatch ? watchMode === "several" : mode === "runs";

  return (
    <div className="space-y-2">
      {isHeaded && !isWatch ? (
        <Segmented
          label="Ends"
          options={HEADED_END_MODES}
          value={mode}
          onChange={choose}
        />
      ) : (
        <Field label="Ends">
          {isWatch ? (
            <PickMenu
              label="Ends"
              summary={
                WATCH_END_MODES.find((option) => option.id === watchMode)
                  ?.label ?? ""
              }
              options={WATCH_END_MODES}
              selected={[watchMode]}
              isMultiple={false}
              onPick={(id) => {
                const picked = WATCH_END_MODES.find(
                  (option) => option.id === id,
                );
                if (picked) chooseForWatch(picked.id);
              }}
            />
          ) : (
            <div className="w-52">
              <Segmented
                label="Ends"
                options={END_MODES}
                value={mode}
                onChange={choose}
              />
            </div>
          )}
        </Field>
      )}
      {showsCount && (
        <Field label={counted.label}>
          <InputGroup
            className={inputVariants({ variant: "sunken", className: "w-52" })}
          >
            <InputGroup.Input
              aria-label={`Number of ${counted.many}`}
              inputMode="numeric"
              value={String(ends?.afterRuns ?? "")}
              onChange={(event) => {
                const count = Number(event.target.value.replace(/\D/g, ""));
                // A watch's count stays "several": one alert is its own choice.
                const least = isWatch ? 2 : 1;
                onChange({ afterRuns: count >= least ? count : counted.first });
              }}
              className={toneVariants({
                tone: "strong",
                className: "text-sm tabular-nums",
              })}
            />
            <InputGroup.Suffix>
              <span className="pe-2 text-sm text-ink-faint">
                {ends?.afterRuns === 1 ? counted.one : counted.many}
              </span>
            </InputGroup.Suffix>
          </InputGroup>
        </Field>
      )}
      {mode === "date" && ends?.onDate && (
        <Field label="Last day">
          <DateField
            aria-label="Last day"
            value={parseDate(ends.onDate)}
            minValue={today(getUserHomeTimezone())}
            onChange={(day) => day && onChange({ onDate: day.toString() })}
            className="w-52"
          >
            <DateField.Group className={EDITOR_FIELD}>
              <DateField.Input>
                {(segment) => <DateField.Segment segment={segment} />}
              </DateField.Input>
            </DateField.Group>
          </DateField>
        </Field>
      )}
    </div>
  );
}
