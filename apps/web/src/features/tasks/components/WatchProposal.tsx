"use client";

import { DateField, InputGroup, Skeleton } from "@heroui/react";
import { parseDate } from "@internationalized/date";
import { toneVariants } from "@shared/cards/tone";
import { format, parseISO, setHours } from "date-fns";
import { type ReactNode, useState } from "react";
import {
  inputVariants,
  skeletonVariants,
} from "@/components/shared/controlVariants";
import { EDITOR_FIELD } from "@/features/tasks/components/editorField";
import PickMenu from "@/features/tasks/components/PickMenu";
import { WatchIcon } from "@/features/tasks/components/WatchIcon";
import WhenEnds from "@/features/tasks/components/WhenEnds";
import { Field } from "@/features/tasks/components/WhenParts";
import type {
  TaskEnds,
  WatchCondition,
  WatchView,
} from "@/features/tasks/model/taskModel.types";
import {
  amount,
  cadenceChoices,
  cadenceLabel,
  DEADLINE_HOUR,
} from "@/features/tasks/model/watchModel";
import { cn } from "@/lib/utils";

/** A fact that is read, not set: on the line a control would take, text where a control's text starts. */
function Reading({ children }: { children: ReactNode }) {
  return (
    <span className="flex h-9 w-52 min-w-0 items-center gap-2 px-2 text-sm text-zinc-100">
      {children}
    </span>
  );
}

/** What the kinds with nothing to set tell you on, in words. */
const TOLD_ON: Partial<Record<WatchView["kind"], string>> = {
  new_items: "Each new one",
  uptime: "When it's down",
};

/** What it tells you on, set in the control its kind takes. */
function TellMe({
  watch,
  onChange,
}: {
  watch: WatchView;
  onChange: (condition: WatchCondition) => void;
}) {
  const { condition } = watch;
  const [today] = useState(() => new Date());
  switch (watch.kind) {
    case "threshold":
      return (
        <Field label="Tell me">
          <InputGroup
            className={inputVariants({ variant: "sunken", className: "w-52" })}
          >
            <InputGroup.Prefix>
              <span className="text-sm text-zinc-500">
                {condition.direction === "above" ? "Over" : "Under"}
              </span>
            </InputGroup.Prefix>
            <InputGroup.Input
              aria-label="Amount"
              inputMode="decimal"
              value={amount(condition.value ?? 0, condition.unit ?? "")}
              onChange={(event) => {
                const value = Number(event.target.value.replace(/[^\d.]/g, ""));
                onChange({ ...condition, value });
              }}
              className={toneVariants({
                tone: "white",
                className: "text-sm tabular-nums",
              })}
            />
          </InputGroup>
        </Field>
      );
    case "state":
      return (
        <Field label="Tell me">
          <PickMenu
            label="Tell me"
            summary={condition.target ?? ""}
            options={(condition.states ?? []).map((state) => ({
              id: state,
              label: state,
            }))}
            selected={condition.target ? [condition.target] : []}
            isMultiple={false}
            onPick={(target) => onChange({ ...condition, target })}
          />
        </Field>
      );
    case "reply_by":
      return (
        <Field label="No reply by">
          <DateField
            aria-label="No reply by"
            value={parseDate(
              format(
                condition.reply_by ? parseISO(condition.reply_by) : today,
                "yyyy-MM-dd",
              ),
            )}
            onChange={(day) =>
              day &&
              onChange({
                ...condition,
                reply_by: setHours(
                  parseISO(day.toString()),
                  DEADLINE_HOUR,
                ).toISOString(),
              })
            }
            className="w-52"
          >
            <DateField.Group className={EDITOR_FIELD}>
              <DateField.Input>
                {(segment) => <DateField.Segment segment={segment} />}
              </DateField.Input>
            </DateField.Group>
          </DateField>
        </Field>
      );
    default:
      return (
        <Field label="Tell me">
          <Reading>{TOLD_ON[watch.kind] ?? "When GAIA finds it"}</Reading>
        </Field>
      );
  }
}

/** The fine print, in one quiet line: a second read, a final state, the expiry. */
function finePrint(watch: WatchView, ends?: TaskEnds): string {
  const lines: string[] = [];
  if (watch.confirmTwice)
    lines.push("Checks twice, a minute apart, to be sure.");
  const final = watch.condition.final_states;
  if (final?.length)
    lines.push(
      `Also ends once it's ${final.map((state) => state.toLowerCase()).join(" or ")}.`,
    );
  if (!ends?.onDate && watch.expiresAt && watch.kind !== "reply_by")
    lines.push(
      `Stops by ${format(parseISO(watch.expiresAt), "MMM d")} unless you renew it.`,
    );
  return lines.join(" ");
}

const LABELS = ["Watches", "Right now", "Tell me", "Checks", "Ends"];

/** The proposal's lines while the first check runs: the same rows, values still coming. */
export function WatchProposalSkeleton({ footnote }: { footnote: ReactNode }) {
  return (
    <div className="space-y-2">
      {LABELS.map((label) => (
        <Field key={label} label={label}>
          <Reading>
            <Skeleton
              className={skeletonVariants({
                surface: "raised",
                className: "h-3.5 w-24",
              })}
            />
          </Reading>
        </Field>
      ))}
      <div className="min-h-7">{footnote}</div>
    </div>
  );
}

/**
 * What GAIA will watch, as five plain lines, each editable where it can be:
 * what it reads, the reading now, what it tells you on, how often, and the end.
 */
export default function WatchProposal({
  watch,
  ends,
  onChange,
  isStale,
  footnote,
}: {
  watch: WatchView;
  ends?: TaskEnds;
  onChange: (watch: WatchView, ends?: TaskEnds) => void;
  /** The sentence was edited since this was read, so it waits on a new check. */
  isStale: boolean;
  /** Replaces the fine print, as the way to check again. */
  footnote?: ReactNode;
}) {
  const choices = cadenceChoices(watch);
  return (
    <div className="space-y-2">
      <div className={cn("space-y-2", isStale && "opacity-50")}>
        <Field label="Watches">
          <Reading>
            <WatchIcon source={watch.source} size={15} />
            <span title={watch.source.label} className="truncate">
              {watch.source.label}
            </span>
          </Reading>
        </Field>
        <Field label="Right now">
          <Reading>
            <span className="truncate tabular-nums">
              {watch.reading?.value}
            </span>
          </Reading>
        </Field>
        <TellMe
          watch={watch}
          onChange={(condition) => onChange({ ...watch, condition }, ends)}
        />
        <Field label="Checks">
          {choices.length > 1 ? (
            <PickMenu
              label="Checks"
              summary={cadenceLabel(watch.everyMinutes)}
              options={choices.map((minutes) => ({
                id: String(minutes),
                label: cadenceLabel(minutes),
              }))}
              selected={[String(watch.everyMinutes)]}
              isMultiple={false}
              onPick={(id) =>
                onChange({ ...watch, everyMinutes: Number(id) }, ends)
              }
            />
          ) : (
            <Reading>{cadenceLabel(watch.everyMinutes)}</Reading>
          )}
        </Field>
        {watch.kind === "reply_by" ? (
          <Field label="Ends">
            <Reading>
              <span className="truncate">
                When {watch.condition.reply_from ?? "they"} replies
              </span>
            </Reading>
          </Field>
        ) : (
          <WhenEnds
            ends={ends}
            unit="alerts"
            onChange={(next) => onChange(watch, next)}
          />
        )}
      </div>
      <div className="min-h-7">
        {footnote ?? (
          <p className="px-1 pt-1 text-xs leading-5 text-zinc-500">
            {finePrint(watch, ends)}
          </p>
        )}
      </div>
    </div>
  );
}
