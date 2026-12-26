"use client";

import type { MascotActivity } from "@shared/mascot/activity";
import { FeelingMascot } from "@/features/chat/gaia/FeelingMascot";
import { MascotMenu } from "@/features/mascot/components/MascotMenu";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { Sparkling } from "./Sparkling";

const FIGURE_PX = 88;
const PROUD: MascotActivity = { state: "idle", mood: "excited" };

/** Over a conversation GAIA started by itself: who did, in its wizard hat, and why it is here. */
export default function CreatedByGAIABanner({
  show,
}: Readonly<{ show: boolean }>) {
  const look = useMascot();
  if (!show) return null;
  return (
    <div className="mx-auto mb-8 flex max-w-md flex-col items-center pt-20 text-center">
      <MascotMenu>
        <FeelingMascot
          look={{ ...look, headwear: "wizard" }}
          size={FIGURE_PX}
          isAlive
          activity={PROUD}
          pokeLabel={`Say hi to ${look.name}`}
        />
      </MascotMenu>
      <h2 className="pt-4 text-xl font-medium text-ink-strong">
        New chat unlocked!
      </h2>
      <p className="pt-1 text-sm text-ink-muted">
        This conversation appeared <Sparkling>automagically</Sparkling>,
        courtesy of GAIA running things behind the scenes.
      </p>
    </div>
  );
}
