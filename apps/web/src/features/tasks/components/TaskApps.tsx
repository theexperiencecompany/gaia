"use client";

import { Popover } from "@heroui/react";
import { PuzzleIcon } from "@icons";

import { shapeVariants } from "@/components/shared/shape";
import { AppIcon, MAX_LOGOS } from "@/features/tasks/components/AppIcon";
import { MenuHeading, Property } from "@/features/tasks/components/Property";
import type { Task, TaskAppRef } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

/**
 * The apps GAIA uses for this task (integration_ids): one by name, several as their
 * logos, all named in the list it opens. One that isn't connected is dimmed here;
 * AppTrouble says what that stops.
 */
export default function TaskApps({ task }: { task: Task }) {
  const { apps } = task;
  if (apps.length === 0) return null;
  const dim = (app: TaskAppRef) =>
    cn("flex", !app.isConnected && "opacity-40 grayscale");
  return (
    <Popover>
      <Property
        label="Apps"
        prefix="Uses"
        icon={<PuzzleIcon className="size-4" />}
      >
        {apps.slice(0, MAX_LOGOS).map((app) => (
          <span key={app.id} className={dim(app)}>
            <AppIcon id={app.id} size={16} />
          </span>
        ))}
        {apps.length === 1 && (
          <span title={apps[0].name} className="truncate">
            {apps[0].name}
          </span>
        )}
        {apps.length > MAX_LOGOS && (
          <span className="text-zinc-500">+{apps.length - MAX_LOGOS}</span>
        )}
      </Property>
      <Popover.Content
        placement="bottom start"
        offset={4}
        className={shapeVariants({
          shape: "md",
          className: "w-56 outline-none",
        })}
      >
        <div className="w-full p-1 pb-2">
          <MenuHeading>Apps</MenuHeading>
          <ul>
            {apps.map((app) => (
              <li
                key={app.id}
                className="flex h-8 items-center gap-2 px-2 text-sm text-zinc-200"
              >
                <span className={dim(app)}>
                  <AppIcon id={app.id} size={16} />
                </span>
                {app.name}
                {!app.isConnected && (
                  <span className="ml-auto text-[13px] text-amber-400">
                    Not connected
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      </Popover.Content>
    </Popover>
  );
}
