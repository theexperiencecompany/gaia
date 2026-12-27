import { CheckListIcon, HelpCircleIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

import { MarkTile } from "@/features/tasks/components/asks/MarkTile";
import { GaiaMark } from "@/features/tasks/components/GaiaMark";

const MARK_PX = 40;

const LISTS: { name: string; means: string; mark: ReactNode }[] = [
  {
    name: "Needs you",
    means: "GAIA waits for your yes or an answer.",
    mark: (
      <MarkTile size={MARK_PX}>
        <HelpCircleIcon />
      </MarkTile>
    ),
  },
  {
    name: "Your to-dos",
    means: "Things only you can do. GAIA reminds you.",
    mark: (
      <MarkTile size={MARK_PX}>
        <CheckListIcon />
      </MarkTile>
    ),
  },
  {
    name: "What GAIA is doing",
    means: "Nothing for you to do here.",
    mark: <GaiaMark size={MARK_PX} />,
  },
];

/** The three lists of the page, and what being in each means. */
export function WhereItIs() {
  return (
    <ul className="w-full space-y-2">
      {LISTS.map(({ name, means, mark }) => (
        <li
          key={name}
          className={surfaceVariants({
            tone: "panel",
            className: "flex items-center gap-4",
          })}
        >
          {mark}
          <p className="leading-6">
            <span className="block text-base font-medium text-ink">{name}</span>
            <span className="block text-ink-muted">{means}</span>
          </p>
        </li>
      ))}
    </ul>
  );
}
