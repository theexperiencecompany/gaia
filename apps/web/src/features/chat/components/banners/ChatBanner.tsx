"use client";

import type { MascotActivity } from "@shared/mascot/activity";
import type { MascotLook } from "@shared/mascot/options";
import type { ReactNode } from "react";
import { FeelingMascot } from "@/features/chat/gaia/FeelingMascot";
import { useChatLook } from "@/features/chat/gaia/useChatLook";
import { MascotMenu } from "@/features/mascot/components/MascotMenu";

const FIGURE_PX = 88;

interface ChatBannerProps {
  /** What it puts on over how it looks in this chat. */
  wears?: Partial<MascotLook>;
  activity: MascotActivity;
  title: string;
  children: ReactNode;
}

/** Over a conversation that is not like the others: GAIA dressed for it, and why. */
export function ChatBanner({
  wears,
  activity,
  title,
  children,
}: Readonly<ChatBannerProps>) {
  const look = useChatLook();
  return (
    <div className="mx-auto mb-8 flex max-w-md flex-col items-center pt-20 text-center">
      <MascotMenu>
        <FeelingMascot
          look={{ ...look, ...wears }}
          size={FIGURE_PX}
          isAlive
          activity={activity}
          pokeLabel={`Say hi to ${look.name}`}
        />
      </MascotMenu>
      <h2 className="pt-5 text-xl font-medium text-ink-strong">{title}</h2>
      <p className="pt-1 text-sm text-pretty text-ink-muted">{children}</p>
    </div>
  );
}
