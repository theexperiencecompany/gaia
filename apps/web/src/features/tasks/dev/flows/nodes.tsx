"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { Handle, type NodeProps, Position } from "@xyflow/react";

import type { DayNode, MomentNode } from "@/features/tasks/dev/flows/layout";
import { MomentNote } from "@/features/tasks/dev/flows/MomentNote";
import { Screen } from "@/features/tasks/dev/flows/Screen";

/** Who a lane is about, and what GAIA knew before the day began. */
export function DayCard({ data: { day } }: NodeProps<DayNode>) {
  return (
    <div className={surfaceVariants({ size: "lg", className: "space-y-4" })}>
      <h2 className="text-3xl font-medium text-balance text-ink">
        {day.person}
      </h2>
      <p className="text-xl leading-7 text-ink-body">{day.who}</p>
      <ul className="space-y-2 text-lg leading-6 text-ink-muted">
        {day.setUp.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

/** One moment: what happened, what GAIA must and must not do, the screen itself, and what the user can do with it. */
export function MomentCard({ data: { dayId, moment } }: NodeProps<MomentNode>) {
  const { at, happens, must, never, shows, next = [] } = moment;
  return (
    <div className="space-y-3 text-ink">
      <Handle type="target" position={Position.Left} style={{ top: 24 }} />
      <header className="space-y-1">
        <p className="text-sm tabular-nums text-ink-muted">{at}</p>
        <h3 className="text-lg leading-6 font-medium">{happens}</h3>
        <p className="text-base leading-6 text-success">{must}</p>
        {never && (
          <p className="text-base leading-6 text-danger">Never: {never}</p>
        )}
      </header>
      {shows ? (
        // To look at: a press here would answer a task that isn't there.
        <div inert className="overflow-hidden rounded-3xl ring-1 ring-line">
          <Screen shows={shows} />
        </div>
      ) : (
        <p
          className={surfaceVariants({
            tone: "panel",
            className: "text-base text-ink-muted",
          })}
        >
          They see nothing new
        </p>
      )}
      {next.length > 0 && (
        <ul className="space-y-2">
          {next.map(({ does }) => (
            <li
              key={does}
              className={surfaceVariants({
                size: "sm",
                className: "relative text-base leading-6",
              })}
            >
              {does}
              <Handle id={does} type="source" position={Position.Right} />
            </li>
          ))}
        </ul>
      )}
      <MomentNote id={`${dayId}/${moment.id}`} />
    </div>
  );
}
