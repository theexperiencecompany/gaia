import type { ComponentType } from "react";

import { AllHere } from "@/features/tasks/components/guide/AllHere";
import { AsksYou } from "@/features/tasks/components/guide/AsksYou";
import { GetsOn } from "@/features/tasks/components/guide/GetsOn";
import { SayIt } from "@/features/tasks/components/guide/SayIt";

export interface Scene {
  title: string;
  line: string;
  Shown: ComponentType;
  /** How long it plays before the next one. */
  lastsMs: number;
}

/** Only for whoever knew Todos and Workflows. */
const MOVED: Scene = {
  title: "Todos and Workflows are one page now",
  line: "Everything you had is here. Nothing was lost, and nothing needs doing.",
  Shown: AllHere,
  lastsMs: 5000,
};

const HOW_IT_WORKS: Scene[] = [
  {
    title: "Say it once",
    line: "In your own words. For now, for every Monday, or for when something happens.",
    Shown: SayIt,
    lastsMs: 6500,
  },
  {
    title: "GAIA gets on with it",
    line: "Many things at once. Open one any time to see what it's doing.",
    Shown: GetsOn,
    lastsMs: 5500,
  },
  {
    title: "Only what needs you comes up",
    line: "Say yes, change it, or tell it what to do instead. Here or in your chat app.",
    Shown: AsksYou,
    lastsMs: 6500,
  },
];

export const scenesFor = (hadThemBefore: boolean): Scene[] =>
  hadThemBefore ? [MOVED, ...HOW_IT_WORKS] : HOW_IT_WORKS;
