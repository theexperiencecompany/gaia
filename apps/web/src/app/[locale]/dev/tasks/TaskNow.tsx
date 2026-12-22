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

import { nowOf } from "./statusModel";
import type { Task } from "./taskModel";

const ICONS: Record<string, ReactNode> = {
  working: <Spinner size="sm" />,
  waiting: <HourglassIcon className="size-4 text-zinc-400" />,
  checking: <Clock01Icon className="size-4 text-zinc-400" />,
  watching: <ViewIcon className="size-4 text-zinc-400" />,
  reminded: <Notification01Icon className="size-4 text-zinc-400" />,
  paused: <PauseIcon className="size-4 text-amber-400" />,
};

/** Where a task stands right now, as one line: what is happening, and when GAIA looks next. */
export default function TaskNow({ task }: { task: Task }) {
  const now = nowOf(task);
  if (!now) return null;
  return (
    <div className="flex items-start gap-2.5 rounded-xl bg-white/[0.05] px-3 py-2.5 text-sm leading-5">
      <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center">
        {ICONS[now.kind]}
      </span>
      <p className="min-w-0 flex-1 text-balance text-zinc-100">{now.text}</p>
      {now.next && (
        <span
          title={`GAIA checks again ${now.next}`}
          className="shrink-0 text-[13px] text-zinc-500"
        >
          {now.next}
        </span>
      )}
    </div>
  );
}
