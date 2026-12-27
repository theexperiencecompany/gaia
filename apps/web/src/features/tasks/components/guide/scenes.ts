import type { ComponentType } from "react";

import { AsksYou } from "@/features/tasks/components/guide/AsksYou";
import { DoesIt } from "@/features/tasks/components/guide/DoesIt";
import { SayIt } from "@/features/tasks/components/guide/SayIt";
import { WhereItIs } from "@/features/tasks/components/guide/WhereItIs";

export interface Scene {
  title: string;
  line: string;
  Shown: ComponentType;
}

/** One invoice from your message to your yes, then where all of it is on the page. */
const SCENES: Scene[] = [
  {
    title: "You say what you want",
    line: "Write it like a message to a friend.",
    Shown: SayIt,
  },
  {
    title: "GAIA does the work",
    line: "You can close the page. It carries on without you.",
    Shown: DoesIt,
  },
  {
    title: "It asks you first",
    line: "Nothing is sent, paid or booked until you say yes.",
    Shown: AsksYou,
  },
];

const WHERE: Scene = {
  title: "Everything is in one of three lists",
  line: "Look at the first one. The rest looks after itself.",
  Shown: WhereItIs,
};

/** Whoever knew Todos and Workflows hears where those went. */
export const scenesFor = (hadThemBefore: boolean): Scene[] => [
  ...SCENES,
  hadThemBefore
    ? {
        ...WHERE,
        line: "Your todos and workflows are already in them. Nothing was lost.",
      }
    : WHERE,
];
