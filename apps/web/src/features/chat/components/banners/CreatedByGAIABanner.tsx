"use client";

import type { MascotActivity } from "@shared/mascot/activity";
import type { MascotLook } from "@shared/mascot/options";
import { ChatBanner } from "./ChatBanner";
import { Sparkling } from "./Sparkling";

const PROUD: MascotActivity = { state: "idle", mood: "excited" };
const WIZARD: Partial<MascotLook> = { headwear: "wizard" };

/** Over a conversation GAIA started by itself: who did, in its wizard hat, and why it is here. */
export default function CreatedByGAIABanner({
  show,
}: Readonly<{ show: boolean }>) {
  if (!show) return null;
  return (
    <ChatBanner wears={WIZARD} activity={PROUD} title="New chat unlocked!">
      This conversation appeared <Sparkling>automagically</Sparkling>, courtesy
      of GAIA running things behind the scenes.
    </ChatBanner>
  );
}
