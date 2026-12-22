"use client";

import { Popover } from "@heroui/react";
import { PuzzleIcon } from "@icons";

import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";
import { appName } from "../marketplace/appModel";
import { AppIcon, MAX_LOGOS } from "./AppIcon";
import { MenuHeading, Property } from "./Property";
import type { Task } from "./taskModel";

/**
 * The apps GAIA uses for this task (integration_ids): one by name, several as their
 * logos, all named in the list it opens. One that isn't connected is dimmed here;
 * AppTrouble says what that stops.
 */
export default function TaskApps({ task }: { task: Task }) {
  const missing = task.disconnected ?? [];
  const apps = [...new Set([...task.integrations, ...missing])];
  if (apps.length === 0) return null;
  const dim = (id: string) =>
    cn("flex", missing.includes(id) && "opacity-40 grayscale");
  return (
    <Popover>
      <Property
        label="Apps"
        prefix="Uses"
        icon={<PuzzleIcon className="size-4" />}
      >
        {apps.slice(0, MAX_LOGOS).map((id) => (
          <span key={id} className={dim(id)}>
            <AppIcon id={id} size={16} />
          </span>
        ))}
        {apps.length === 1 && (
          <span title={appName(apps[0])} className="truncate">
            {appName(apps[0])}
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
            {apps.map((id) => (
              <li
                key={id}
                className="flex h-8 items-center gap-2 px-2 text-sm text-zinc-200"
              >
                <span className={dim(id)}>
                  <AppIcon id={id} size={16} />
                </span>
                {appName(id)}
                {missing.includes(id) && (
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
