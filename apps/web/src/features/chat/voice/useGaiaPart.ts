"use client";

import type { MascotActivity } from "@shared/mascot/activity";
import { useEffect, useState } from "react";
import { useCall } from "@/stores/voiceModeStore";
import type { CallPhase } from "./callState";

/** What GAIA does, for how long, before the next; the last stays. */
type Scene = readonly (readonly [
  activity: MascotActivity | null,
  ms: number,
])[];

const face = (mood: string): MascotActivity => ({ state: "idle", mood });
const STAYS = Number.POSITIVE_INFINITY;

/** Nobody says anything: it hopes, gets bored, and nods off. */
const PATIENCE: Scene = [
  [face("hopeful"), 7000],
  [face("curious"), 5000],
  [face("bored"), 6000],
  [face("sleepy"), STAYS],
];
const SCENES = {
  // Glad to have talked, on its way back to its place in the chat.
  off: [
    [face("wink"), 1300],
    [null, STAYS],
  ],
  opens: [[face("excited"), 900], ...PATIENCE],
  answered: [[face("beam"), 1400], ...PATIENCE],
  muted: [[{ state: "asleep" }, STAYS]],
  listens: [
    [face("curious"), 1800],
    [face("focused"), 3200],
    [face("happy"), 1600],
    [face("focused"), 4200],
    [face("amazed"), 1400],
    [face("focused"), STAYS],
  ],
  // It has understood; from then on its work says what to act out.
  working: [
    [face("happy"), 700],
    [null, STAYS],
  ],
  talks: [
    [face("happy"), 1900],
    [face("beam"), 1300],
    [face("happy"), STAYS],
  ],
  asks: [[face("curious"), STAYS]],
} satisfies Record<string, Scene>;

function useScene(name: keyof typeof SCENES): MascotActivity | undefined {
  // A page that opens without a call has none to be glad about.
  const [at, setAt] = useState({
    name,
    nth: name === "off" ? SCENES.off.length - 1 : 0,
  });
  const nth = at.name === name ? at.nth : 0;
  const scene: Scene = SCENES[name];
  const [activity, ms] = scene[nth];
  useEffect(() => {
    if (ms === STAYS) return;
    const timer = setTimeout(() => setAt({ name, nth: nth + 1 }), ms);
    return () => clearTimeout(timer);
  }, [name, nth, ms]);
  return activity ?? undefined;
}

/** A question makes GAIA look at you for the answer. */
const isAsking = (saying: string) => /\?\s*$/.test(saying);

function sceneOf({
  phase,
  isMuted,
  saying,
  hasAnswered,
}: ReturnType<typeof useCall>): keyof typeof SCENES {
  const canListen: Record<CallPhase, boolean> = {
    off: false,
    connecting: true,
    waiting: true,
    you: true,
    working: false,
    gaia: false,
  };
  if (phase === "off") return "off";
  if (isMuted && canListen[phase]) return "muted";
  if (phase === "you") return "listens";
  if (phase === "working") return "working";
  if (phase === "gaia") return isAsking(saying) ? "asks" : "talks";
  return hasAnswered ? "answered" : "opens";
}

/** GAIA's part in a call; undefined leaves it to what the conversation has it do. */
export const useGaiaPart = (): MascotActivity | undefined =>
  useScene(sceneOf(useCall()));
