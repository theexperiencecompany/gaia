"use client";

import { Input } from "@heroui/react";
import { Calendar03Icon, Clock01Icon, Moon02Icon, Sun03Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { format, parseISO } from "date-fns";
import { useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LaterRow } from "@/features/tasks/components/asks/LaterRow";
import type { Later } from "@/features/tasks/model/askWays.types";
import { atMoment } from "@/features/tasks/model/momentWords";

const MARKS = [
  { is: "Tonight", Icon: Moon02Icon },
  { is: "Tomorrow", Icon: Sun03Icon },
];
/** How the browser's own date and time field reads and writes a moment. */
const FIELD_FORMAT = "yyyy-MM-dd'T'HH:mm";
const asField = (at: Date) => format(at, FIELD_FORMAT);

/** When to be asked again: the few times that are nearly always right, or one of your own. */
export function LaterTimes({ later: { times, onPick } }: { later: Later }) {
  /** What the field says; unset until you ask for a time of your own. */
  const [own, setOwn] = useState<string>();
  const at = own ? new Date(own) : undefined;
  return (
    <ul aria-label="Ask me again" className="@container p-1.5">
      {times.map(({ label, when, at, said }) => {
        const { Icon } = MARKS.find(({ is }) => is === label) ?? {
          Icon: Calendar03Icon,
        };
        return (
          <li key={label}>
            <LaterRow
              icon={<Icon className="size-5" />}
              label={label}
              when={when}
              onPress={() => onPick({ at, said })}
            />
          </li>
        );
      })}
      <li>
        {own === undefined ? (
          <LaterRow
            icon={<Clock01Icon className="size-5" />}
            label="Pick a time"
            onPress={() => setOwn(asField(parseISO(times[0].at)))}
          />
        ) : (
          <div className="flex items-center gap-2 px-1 py-1">
            <Input
              type="datetime-local"
              aria-label="When to ask you again"
              value={own}
              min={asField(new Date())}
              onChange={(event) => setOwn(event.target.value)}
              className={inputVariants({
                variant: "sunken",
                className: toneVariants({
                  tone: "strong",
                  // Safari zooms the page into a field set smaller than this.
                  className: "h-10 min-w-0 flex-1 text-base",
                }),
              })}
            />
            <GaiaButton
              variant="primary"
              isDisabled={!at || at <= new Date()}
              onPress={() =>
                at &&
                onPick({ at: at.toISOString(), said: `Back ${atMoment(at)}` })
              }
              className="h-10"
            >
              Set
            </GaiaButton>
          </div>
        )}
      </li>
    </ul>
  );
}
