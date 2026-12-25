"use client";

import {
  CheckmarkCircle02Icon,
  ComputerRemoveIcon,
  StopCircleIcon,
} from "@icons";
import type { SettledHandoffStatus } from "@shared/cards/useHandoffDecision";
import type { ComponentType, ReactNode } from "react";

/** Why a live page is over: how the user's step was settled, or a link nobody can open any more. */
export type LiveEnding = SettledHandoffStatus | "gone";

const ENDINGS: Record<
  LiveEnding,
  {
    icon: ComponentType<{ className?: string }>;
    title: string;
    body: string;
  }
> = {
  completed: {
    icon: CheckmarkCircle02Icon,
    title: "All done here",
    body: "GAIA is carrying on with the task. You can close this page and go back to your chat.",
  },
  cancelled: {
    icon: StopCircleIcon,
    title: "Task stopped",
    body: "You can close this page and go back to your chat.",
  },
  timeout: {
    icon: StopCircleIcon,
    title: "This step ran out of time",
    body: "The task was stopped. Go back to your chat to start it again.",
  },
  failed: {
    icon: ComputerRemoveIcon,
    title: "The browser closed",
    body: "Go back to your chat to see what happened.",
  },
  gone: {
    icon: ComputerRemoveIcon,
    title: "This link has ended",
    body: "Go back to your chat with GAIA to carry on.",
  },
};

/** The live page once it is over: what happened and where to go, with nothing left to press. */
export function LiveEnded({ ending }: Readonly<{ ending: LiveEnding }>) {
  const { icon: Icon, title, body } = ENDINGS[ending];
  return (
    <LiveNotice
      icon={<Icon className="size-8 text-ink-muted" />}
      title={title}
      body={body}
    />
  );
}

/** One message in the middle of the live page, with an optional way on. */
export function LiveNotice({
  icon,
  title,
  body,
  action,
}: Readonly<{
  icon: ReactNode;
  title: string;
  body?: string;
  action?: ReactNode;
}>) {
  return (
    <div
      role="status"
      className="flex h-full flex-col items-center justify-center gap-3 px-8 pb-16 text-center"
    >
      {icon}
      <p className="text-base font-semibold text-ink">{title}</p>
      {body && <p className="max-w-xs text-sm text-ink-muted">{body}</p>}
      {action}
    </div>
  );
}
