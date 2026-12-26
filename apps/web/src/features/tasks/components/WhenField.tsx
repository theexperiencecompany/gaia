"use client";

import { Calendar, Input, Popover, Separator, TimeField } from "@heroui/react";
import { FilterHorizontalIcon, WebhookIcon } from "@icons";
import { getLocalTimeZone, parseDate, Time } from "@internationalized/date";
import { toneVariants } from "@shared/cards/tone";
import { describeCron } from "@shared/utils/cron";
import { format } from "date-fns";
import { useLocale } from "next-intl";
import { type ReactNode, useMemo, useRef, useState } from "react";
import { I18nProvider } from "react-aria-components";
import { calendarVariants } from "@/components/shared/calendarVariants";
import {
  inputVariants,
  separatorVariants,
} from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { AppIcon } from "@/features/tasks/components/AppIcon";
import EventPane from "@/features/tasks/components/EventPane";
import { EDITOR_FIELD } from "@/features/tasks/components/editorField";
import PickMenu from "@/features/tasks/components/PickMenu";
import { PropertyRow } from "@/features/tasks/components/PropertyRow";
import Segmented from "@/features/tasks/components/Segmented";
import { TimezoneAutocomplete } from "@/features/tasks/components/TimezoneAutocomplete";
import { WHEN_ICONS } from "@/features/tasks/components/taskIcons";
import { WatchIcon } from "@/features/tasks/components/WatchIcon";
import WhenEnds from "@/features/tasks/components/WhenEnds";
import { Field, TextAction } from "@/features/tasks/components/WhenParts";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type {
  TaskWhen,
  WhenKind,
} from "@/features/tasks/model/taskModel.types";
import { watchEndsLabel } from "@/features/tasks/model/watchModel";
import {
  DEFAULT_REPEAT,
  endsLabel,
  firstTimes,
  fromCron,
  inDays,
  NO_WHEN,
  nextOf,
  onDate,
  onSchedule,
  type Repeat,
  toCron,
  type WeekCount,
  weekOf,
  weeksLabel,
} from "@/features/tasks/model/whenModel";
import { getUserHomeTimezone } from "@/lib/timezone";
import { cn } from "@/lib/utils";
import {
  getAllTimezones,
  getTimezoneInfo,
  normalizeTimezone,
} from "@/utils/timezoneUtils";

type Mode = "date" | "repeat" | "event";
type Change = (when: TaskWhen) => void;

const MODES: { key: Mode; label: string; kinds: WhenKind[] }[] = [
  { key: "date", label: "Date", kinds: ["at"] },
  { key: "repeat", label: "Repeat", kinds: ["schedule"] },
  // A watch and a webhook are things that happen too, so they are chosen with the app events.
  { key: "event", label: "Event", kinds: ["event", "watch"] },
];

const modeOf = (when: TaskWhen) =>
  MODES.find((item) => item.kinds.includes(when.kind))?.key;

const calendar = calendarVariants();

/** The mark of what starts it: the watched source, the app, a webhook, or its kind. */
function WhenMark({ when }: { when: TaskWhen }) {
  if (when.watch) return <WatchIcon source={when.watch.source} size={15} />;
  if (when.app) return <AppIcon id={when.app} size={15} />;
  const Icon = when.webhook ? WebhookIcon : WHEN_ICONS[when.kind];
  return <Icon className="size-4 shrink-0 text-ink-faint" />;
}

/** When a task is due or runs, on one line. The detail is one click away. */
function WhenValue({ when, unset }: { when: TaskWhen; unset: string }) {
  if (!when.label) return <span className="text-ink-faint">{unset}</span>;
  return (
    <span
      className={cn(
        "flex min-w-0 items-center gap-1.5 text-ink",
        when.isToday && "text-success",
        when.overdue && "text-danger",
      )}
    >
      <WhenMark when={when} />
      <span className="truncate">
        {when.overdue ? `Overdue, ${when.label}` : when.label}
      </span>
      {when.condition && (
        <FilterHorizontalIcon
          aria-label="Filtered"
          className="size-3.5 shrink-0 text-ink-faint"
        />
      )}
    </span>
  );
}

/** One day among a few: a 32px circle, on the accent while chosen. */
function DayPick({
  isSelected,
  onPress,
  label,
  isSunken = false,
  children,
}: {
  isSelected: boolean;
  onPress: () => void;
  label: string;
  /** Sits in its own well when off, as a weekday does. */
  isSunken?: boolean;
  children: ReactNode;
}) {
  const unpicked = isSunken ? "sunken" : "raised-ghost";
  return (
    <GaiaButton
      size="sm"
      variant={isSelected ? "primary" : unpicked}
      tone={isSelected ? "default" : "muted"}
      inset="none"
      isIconOnly
      aria-label={label}
      aria-pressed={isSelected}
      onPress={onPress}
      className={cn(
        "size-8 min-w-0 text-xs tabular-nums",
        isSelected && "font-medium",
      )}
    >
      {children}
    </GaiaButton>
  );
}

function ClockField({
  hour,
  minute,
  onChange,
}: {
  hour: number;
  minute: number;
  onChange: (hour: number, minute: number) => void;
}) {
  return (
    <TimeField
      aria-label="Time"
      hourCycle={12}
      shouldForceLeadingZeros
      value={new Time(hour, minute)}
      onChange={(time) => time && onChange(time.hour, time.minute)}
      className="w-auto"
    >
      <TimeField.Group className={EDITOR_FIELD}>
        <TimeField.Input>
          {(segment) => <TimeField.Segment segment={segment} />}
        </TimeField.Input>
      </TimeField.Group>
    </TimeField>
  );
}

const QUICK_DATES = [
  { label: "Today", days: 0 },
  { label: "Tomorrow", days: 1 },
  { label: "Next week", days: 7 },
];

function DatePane({ when, onChange }: { when: TaskWhen; onChange: Change }) {
  const date = when.kind === "at" ? when.date : undefined;
  const time = date ? when.time : undefined;
  const [hour, minute] = (time ?? "9:00").split(":").map(Number);

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-3 gap-1.5">
        {QUICK_DATES.map((quick) => (
          <GaiaButton
            key={quick.label}
            size="sm"
            variant="sunken"
            tone="body"
            inset="none"
            onPress={() => onChange(inDays(quick.days, time))}
            className="h-9 min-w-0 text-sm"
          >
            {quick.label}
          </GaiaButton>
        ))}
      </div>
      <Calendar
        aria-label="Date"
        value={date ? parseDate(date) : null}
        onChange={(day) =>
          onChange(onDate(day.toDate(getLocalTimeZone()), time))
        }
        className={calendar.base()}
      >
        <Calendar.Header className={calendar.header()}>
          <Calendar.NavButton
            slot="previous"
            className={calendar.navButton()}
          />
          <Calendar.Heading className={calendar.heading()} />
          <Calendar.NavButton slot="next" className={calendar.navButton()} />
        </Calendar.Header>
        <Calendar.Grid weekdayStyle="narrow" className={calendar.grid()}>
          <Calendar.GridHeader>
            {(day) => (
              <Calendar.HeaderCell className={calendar.headerCell()}>
                {day}
              </Calendar.HeaderCell>
            )}
          </Calendar.GridHeader>
          <Calendar.GridBody>
            {(day) => <Calendar.Cell date={day} className={calendar.cell()} />}
          </Calendar.GridBody>
        </Calendar.Grid>
      </Calendar>
      {date && (
        <Field label="Time">
          {time ? (
            <div className="flex items-center gap-2">
              <ClockField
                hour={hour}
                minute={minute}
                onChange={(h, m) =>
                  onChange(
                    onDate(
                      parseDate(date).toDate(getLocalTimeZone()),
                      `${h}:${String(m).padStart(2, "0")}`,
                    ),
                  )
                }
              />
              <TextAction
                onPress={() =>
                  onChange(onDate(parseDate(date).toDate(getLocalTimeZone())))
                }
              >
                Remove
              </TextAction>
            </div>
          ) : (
            <TextAction
              onPress={() =>
                onChange(
                  onDate(parseDate(date).toDate(getLocalTimeZone()), "9:00"),
                )
              }
            >
              Add a time
            </TextAction>
          )}
        </Field>
      )}
    </div>
  );
}

const EVERY: { key: Repeat["every"]; label: string }[] = [
  { key: "day", label: "Daily" },
  { key: "week", label: "Weekly" },
  { key: "month", label: "Monthly" },
];

/** Monday first, by the cron day number each stands for. */
const WEEK = [
  { day: 1, letter: "M", name: "Monday" },
  { day: 2, letter: "T", name: "Tuesday" },
  { day: 3, letter: "W", name: "Wednesday" },
  { day: 4, letter: "T", name: "Thursday" },
  { day: 5, letter: "F", name: "Friday" },
  { day: 6, letter: "S", name: "Saturday" },
  { day: 0, letter: "S", name: "Sunday" },
];

const MONTH_DAYS = Array.from({ length: 31 }, (_, index) => index + 1);
/** The last day every month has; a later one is skipped in shorter months. */
const LAST_COMMON_DAY = 28;

/** How far apart the weeks a repeat runs in are offered; one GAIA set to another number is listed too. */
const WEEK_COUNTS = [1, 2, 3, 4, 6, 8, 12];

/** Which weeks a weekly repeat runs in, and which of them comes first. */
function WeeksField({
  repeat,
  count,
  onChange,
}: {
  repeat: Repeat;
  count: WeekCount;
  onChange: (count: WeekCount) => void;
}) {
  const everyWeeks = count.everyWeeks ?? 1;
  const offered = [...new Set([...WEEK_COUNTS, everyWeeks])].sort(
    (a, b) => a - b,
  );
  const next = nextOf(repeat, everyWeeks, count.weeksFrom);
  const dayOf = (date: Date) => format(date, "EEE, MMM d");
  return (
    <>
      <Field label="Weeks">
        <PickMenu
          label="Weeks"
          summary={weeksLabel(everyWeeks)}
          options={offered.map((weeks) => ({
            id: String(weeks),
            label: weeksLabel(weeks),
          }))}
          selected={[String(everyWeeks)]}
          isMultiple={false}
          onPick={(id) =>
            onChange({
              everyWeeks: Number(id),
              weeksFrom: weekOf(firstTimes(repeat, 1)[0]),
            })
          }
        />
      </Field>
      {everyWeeks > 1 && (
        <Field label="Next one">
          <PickMenu
            label="Next one"
            summary={dayOf(next)}
            options={firstTimes(repeat, everyWeeks).map((time) => ({
              id: weekOf(time),
              label: dayOf(time),
            }))}
            selected={[weekOf(next)]}
            isMultiple={false}
            onPick={(weeksFrom) => onChange({ everyWeeks, weeksFrom })}
          />
        </Field>
      )}
    </>
  );
}

type Zone = { value: string; label: string; offset: string };

/** Every zone, worked out once: about 400 of them, each formatted for its offset. */
let everyZone: Zone[] | undefined;
const allZones = (): Zone[] => {
  everyZone ??= getAllTimezones().map(({ value, label, offset }) => ({
    value,
    label,
    offset,
  }));
  return everyZone;
};

function TimezoneField({
  timezone,
  onChange,
}: {
  timezone: string;
  onChange: (timezone: string) => void;
}) {
  const current = normalizeTimezone(timezone);
  // Opening the editor needs only your own zone; the list waits until you go to change it.
  const [isChoosing, setIsChoosing] = useState(false);
  const options = useMemo(() => {
    const own = getTimezoneInfo(current);
    const all = isChoosing ? allZones() : [];
    return all.some((zone) => zone.value === current) ? all : [own, ...all];
  }, [current, isChoosing]);
  return (
    <div
      onFocusCapture={() => setIsChoosing(true)}
      onPointerEnter={() => setIsChoosing(true)}
    >
      <TimezoneAutocomplete
        timezone={current}
        options={options}
        onChange={onChange}
        className={inputVariants({ variant: "sunken", className: "w-52" })}
      />
    </div>
  );
}

function RepeatPane({
  when,
  onChange,
  forGaia,
  limit,
}: {
  when: TaskWhen;
  onChange: Change;
  forGaia: boolean;
  /** When it stops on its own, with the other settings of the repeat. */
  limit?: ReactNode;
}) {
  const cron = when.cron ?? "";
  const timezone = when.timezone ?? getUserHomeTimezone();
  const parsed = fromCron(cron);
  const [isCustom, setIsCustom] = useState(parsed === null);
  const repeat = parsed ?? DEFAULT_REPEAT;
  const set = (patch: Partial<Repeat>, count: WeekCount = when) =>
    onChange(onSchedule(toCron({ ...repeat, ...patch }), timezone, count));
  const zone = forGaia && (
    <Field label="Timezone">
      <TimezoneField
        timezone={timezone}
        onChange={(next) => onChange(onSchedule(cron, next, when))}
      />
    </Field>
  );

  if (isCustom) {
    return (
      <div className="space-y-1">
        <Input
          aria-label="Cron expression"
          value={cron}
          onChange={(event) =>
            onChange(onSchedule(event.target.value, timezone, when))
          }
          placeholder="0 9 * * 1-5"
          className={inputVariants({
            variant: "sunken",
            className: toneVariants({
              tone: "strong",
              className: "w-full font-mono text-sm",
            }),
          })}
        />
        <p className="px-0.5 pt-1 text-xs text-ink-faint">
          {describeCron(cron) ?? "minute, hour, day, month, weekday"}
        </p>
        {zone}
        {limit}
        <TextAction
          onPress={() => {
            setIsCustom(false);
            if (!parsed) onChange(onSchedule(toCron(DEFAULT_REPEAT), timezone));
          }}
        >
          Pick days and a time instead
        </TextAction>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <Segmented
        label="How often"
        options={EVERY}
        value={repeat.every}
        onChange={(every) => set({ every })}
      />

      {repeat.every === "week" && (
        <div className="grid grid-cols-7 justify-items-center py-1">
          {WEEK.map(({ day, letter, name }) => {
            const isOn = repeat.days.includes(day);
            return (
              <DayPick
                key={day}
                label={name}
                isSelected={isOn}
                isSunken
                onPress={() => {
                  const days = isOn
                    ? repeat.days.filter((other) => other !== day)
                    : [...repeat.days, day];
                  if (days.length > 0) set({ days });
                }}
              >
                {letter}
              </DayPick>
            );
          })}
        </div>
      )}

      {repeat.every === "month" && (
        <div className="py-1">
          <div className="grid grid-cols-7 justify-items-center gap-y-0.5">
            {MONTH_DAYS.map((day) => (
              <DayPick
                key={day}
                label={`Day ${day}`}
                isSelected={repeat.dayOfMonth === day}
                onPress={() => set({ dayOfMonth: day })}
              >
                {day}
              </DayPick>
            ))}
          </div>
          {repeat.dayOfMonth > LAST_COMMON_DAY && (
            <p className="px-0.5 pt-2 text-xs text-ink-faint">
              Months without a day {repeat.dayOfMonth} are skipped.
            </p>
          )}
        </div>
      )}

      <div className="space-y-2">
        {repeat.every === "week" && (
          <WeeksField
            repeat={repeat}
            count={when}
            onChange={(count) => set({}, count)}
          />
        )}
        <Field label="Time">
          <ClockField
            hour={repeat.hour}
            minute={repeat.minute}
            onChange={(hour, minute) => set({ hour, minute })}
          />
        </Field>
        {zone}
        {limit}
      </div>
      {forGaia && (
        <TextAction onPress={() => setIsCustom(true)}>
          Use a cron expression
        </TextAction>
      )}
    </div>
  );
}

function WhenEditor({
  when,
  onChange,
  forGaia,
  unset,
  onClear,
}: {
  when: TaskWhen;
  onChange: Change;
  forGaia: boolean;
  unset: string;
  onClear: () => void;
}) {
  const modes = MODES.filter((mode) => forGaia || mode.key !== "event");
  const limit = forGaia && isRepeating(when) && (
    <WhenEnds
      ends={when.ends}
      onChange={(ends) => onChange({ ...when, ends })}
    />
  );
  // A limit belongs to the repeat, so editing the days or the event keeps it.
  const change: Change = (next) =>
    onChange(
      isRepeating(next) && isRepeating(when)
        ? { ...next, ends: when.ends }
        : next,
    );
  const [mode, setMode] = useState<Mode>(() => modeOf(when) ?? "date");

  // What each mode held before you switched away, so looking at another one loses nothing.
  const kept = useRef<Partial<Record<Mode, TaskWhen>>>({});

  const choose = (next: Mode) => {
    if (next === mode) return;
    const current = modeOf(when);
    if (current) kept.current[current] = when;
    setMode(next);
    const before = kept.current[next];
    if (before) onChange(before);
    // Repeating has a sensible default, so choosing it sets it; a date and an event are picked.
    else if (next === "repeat" && when.kind !== "schedule") {
      change(onSchedule(toCron(DEFAULT_REPEAT), getUserHomeTimezone()));
    }
  };

  return (
    <div className="w-full space-y-3">
      <Segmented
        label="When"
        options={modes.map((item) => {
          const Icon = WHEN_ICONS[item.kinds[0]];
          return {
            key: item.key,
            label: item.label,
            icon: <Icon className="size-3.5" />,
          };
        })}
        value={mode}
        onChange={choose}
      />

      {mode === "date" && <DatePane when={when} onChange={onChange} />}
      {mode === "repeat" && when.kind === "schedule" && (
        <RepeatPane
          when={when}
          onChange={change}
          forGaia={forGaia}
          limit={limit}
        />
      )}
      {mode === "event" && (
        <EventPane when={when} onChange={change} limit={limit} />
      )}

      {when.kind !== "anytime" && (
        <>
          <Separator className={separatorVariants({ surface: "raised" })} />
          <TextAction onPress={onClear}>{unset}</TextAction>
        </>
      )}
    </div>
  );
}

/** The When editor under whatever opens it: a row's value, or a fact in the panel. */
export function WhenPopover({
  when,
  onChange,
  forGaia,
  unset,
  isOpen,
  onOpenChange,
  heading,
  children,
}: {
  when: TaskWhen;
  onChange: Change;
  forGaia: boolean;
  /** What having no When means here. */
  unset: string;
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  /** Names the editor where nothing beside it does. */
  heading?: string;
  children: ReactNode;
}) {
  // React Aria formats dates and times in the app's locale, not the browser's.
  const locale = useLocale();
  return (
    <Popover isOpen={isOpen} onOpenChange={onOpenChange}>
      {children}
      <Popover.Content
        placement="bottom start"
        offset={6}
        className={shapeVariants({
          shape: "xl",
          className: "w-[21rem] overflow-y-auto",
        })}
      >
        <I18nProvider locale={locale}>
          <div className="p-3 leading-5">
            {heading && (
              <p className="px-1 pb-2 text-sm font-medium text-ink-muted">
                {heading}
              </p>
            )}
            <WhenEditor
              when={when}
              onChange={onChange}
              forGaia={forGaia}
              unset={unset}
              onClear={() => {
                onChange(NO_WHEN);
                onOpenChange(false);
              }}
            />
          </div>
        </I18nProvider>
      </Popover.Content>
    </Popover>
  );
}

/** The When row of a form: its value in a line, and the limit it carries. */
export default function WhenField({
  when,
  onChange,
  forGaia,
}: {
  when: TaskWhen;
  onChange: Change;
  forGaia: boolean;
}) {
  const [isOpen, setIsOpen] = useState(false);
  // Handed over with no When, GAIA starts the moment the task is made.
  const unset = forGaia ? "Now" : "No date";
  let ends: string | undefined;
  if (when.watch) ends = watchEndsLabel(when);
  else if (forGaia && isRepeating(when) && when.ends)
    ends = endsLabel(when.ends);
  return (
    <>
      <PropertyRow label="When">
        <WhenPopover
          when={when}
          onChange={onChange}
          forGaia={forGaia}
          unset={unset}
          isOpen={isOpen}
          onOpenChange={setIsOpen}
        >
          <GaiaButton
            size="sm"
            variant="property"
            inset="tight"
            aria-label="When"
            className="-ml-2 h-8 min-w-0 flex-1 justify-start text-sm"
          >
            <WhenValue when={when} unset={unset} />
          </GaiaButton>
        </WhenPopover>
      </PropertyRow>
      {ends && (
        <PropertyRow label="Ends">
          {/* The limit is set in the When editor, so its row opens that editor. */}
          <GaiaButton
            size="sm"
            variant="property"
            tone="ink"
            inset="tight"
            aria-label="Ends"
            onPress={() => setIsOpen(true)}
            className="-ml-2 h-8 min-w-0 justify-start text-sm tabular-nums"
          >
            {ends}
          </GaiaButton>
        </PropertyRow>
      )}
    </>
  );
}
