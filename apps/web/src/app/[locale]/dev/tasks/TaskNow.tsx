"use client";

import { Spinner } from "@heroui/react";
import {
  Clock01Icon,
  HourglassIcon,
  Notification01Icon,
  PauseIcon,
  ViewIcon,
} from "@icons";
import type { ReactNode } from "react";

import { StaticProperty } from "./Property";
import { type Now, nowOf } from "./statusModel";
import type { Task } from "./taskModel";

const ICONS: Record<Now["kind"], ReactNode> = {
  working: <Spinner size="sm" />,
  waiting: <HourglassIcon className="size-4" />,
  checking: <Clock01Icon className="size-4" />,
  watching: <ViewIcon className="size-4" />,
  reminded: <Notification01Icon className="size-4" />,
  paused: <PauseIcon className="size-4" />,
};

/** Where a task stands right now, as the first property: what is happening, and when GAIA looks next. */
export default function TaskNow({ task }: { task: Task }) {
  const now = nowOf(task);
  if (!now) return null;
  return (
    <StaticProperty
      label="Status"
      icon={ICONS[now.kind]}
      color={now.kind === "paused" ? "text-amber-400" : undefined}
      after={
        now.next && (
          <span
            title={`GAIA checks again ${now.next}`}
            className="ml-auto shrink-0 text-[13px] text-zinc-500"
          >
            {now.next}
          </span>
        )
      }
    >
      <span>{now.text}</span>
    </StaticProperty>
  );
}
