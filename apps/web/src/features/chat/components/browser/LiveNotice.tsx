"use client";

import type { SettledHandoffStatus } from "@shared/cards/useHandoffDecision";
import type { MascotActivity } from "@shared/mascot/activity";
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TOUCH_SCREEN_QUERY } from "@/features/browser/constants";
import { Mascot } from "@/features/mascot/components/Mascot";
import useMediaQuery from "@/hooks/ui/useMediaQuery";

/** Why a live page is over: how the user's step was settled, or a link nobody can open any more. */
export type LiveEnding = SettledHandoffStatus | "gone";

const ENDINGS: Record<
  LiveEnding,
  {
    activity: MascotActivity;
    title: string;
    body: string;
  }
> = {
  completed: {
    activity: { state: "done" },
    title: "All done here",
    body: "I'm carrying on. Go back to your chat, I'll tell you there when it's finished.",
  },
  cancelled: {
    activity: { state: "idle" },
    title: "Task stopped",
    body: "Nothing more happens here. You can go back to your chat.",
  },
  timeout: {
    activity: { state: "asleep" },
    title: "This step ran out of time",
    body: "The task was stopped. Go back to your chat to start it again.",
  },
  failed: {
    activity: { state: "stuck" },
    title: "The browser closed",
    body: "Go back to your chat to see what happened.",
  },
  gone: {
    activity: { state: "nothing" },
    title: "This link has ended",
    body: "Go back to your chat with GAIA to carry on.",
  },
};
const MASCOT_PX = 128;

/** The chat apps a link is sent in, each opened where the user left it: at the chat. */
const CHAT_APPS: Record<string, { name: string; url: string } | undefined> = {
  imessage: { name: "Messages", url: "messages://" },
  telegram: { name: "Telegram", url: "tg://" },
  whatsapp: { name: "WhatsApp", url: "whatsapp://" },
  slack: { name: "Slack", url: "slack://open" },
  discord: { name: "Discord", url: "discord://" },
};

/** The live page once it is over: what happened, and the way back to the chat its link came from. */
export function LiveEnded({
  ending,
  chat,
}: Readonly<{ ending: LiveEnding; chat: string | null }>) {
  const { activity, title, body } = ENDINGS[ending];
  // A computer may have the chat open anywhere; a phone has it in its app.
  const isPhone = useMediaQuery(TOUCH_SCREEN_QUERY);
  const app = isPhone && chat ? CHAT_APPS[chat] : undefined;
  return (
    <LiveNotice
      icon={
        <Mascot
          look={DEFAULT_MASCOT}
          size={MASCOT_PX}
          activity={activity}
          isAlive
        />
      }
      title={title}
      body={body}
      action={
        app && (
          <GaiaButton
            size="lg"
            className="mt-3"
            onPress={() => window.location.assign(app.url)}
          >
            Back to {app.name}
          </GaiaButton>
        )
      }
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
