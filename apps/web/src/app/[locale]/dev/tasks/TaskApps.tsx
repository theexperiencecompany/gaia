"use client";

import { Popover } from "@heroui/react";
import { PuzzleIcon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { appName } from "../marketplace/appModel";
import { AppIcon } from "./AppIcon";
import { MenuHeading, Property } from "./Property";
import { isRepeating, type Task } from "./taskModel";

/** Logos a row has room for before the rest become a count. */
const MAX_LOGOS = 5;

/**
 * The apps GAIA uses for this task (integration_ids): one by name, several as
 * their logos, all of them named in the list it opens. One that is
 * not connected turns into the action that connects it; a task the lost connection
 * paused runs again after.
 */
export default function TaskApps({
  task,
  update,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
}) {
  const missing = task.disconnected ?? [];
  const connected = task.integrations.filter((id) => !missing.includes(id));
  if (connected.length === 0 && missing.length === 0) return null;
  const next = missing[0];
  const wasConnected = task.pauseReason === "integration_expired";
  // Paused for want of an app, lost or never connected: connecting the last one starts it.
  const isWaitingOnApps =
    wasConnected || task.pauseReason === "integration_missing";

  const connect = () => {
    const rest = missing.filter((id) => id !== next);
    const isClear = rest.length === 0 && isWaitingOnApps;
    update({
      disconnected: rest,
      ...(isClear && {
        pauseReason: undefined,
        state: isRepeating(task.when) ? "standing" : "running",
      }),
    });
  };

  return (
    <>
      {connected.length > 0 && (
        <Popover>
          <Property
            label="Apps"
            prefix="Uses"
            icon={<PuzzleIcon className="size-4" />}
          >
            {connected.slice(0, MAX_LOGOS).map((id) => (
              <AppIcon key={id} id={id} size={16} />
            ))}
            {connected.length === 1 && (
              <span className="truncate">{appName(connected[0])}</span>
            )}
            {connected.length > MAX_LOGOS && (
              <span className="text-zinc-500">
                +{connected.length - MAX_LOGOS}
              </span>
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
                {connected.map((id) => (
                  <li
                    key={id}
                    className="flex h-8 items-center gap-2 px-2 text-sm text-zinc-200"
                  >
                    <AppIcon id={id} size={16} />
                    {appName(id)}
                  </li>
                ))}
              </ul>
            </div>
          </Popover.Content>
        </Popover>
      )}
      {next && (
        <GaiaButton
          size="sm"
          variant="warning-soft"
          inset="tight"
          onPress={connect}
          className="my-1 h-8 min-w-0 gap-1.5 text-[13px]"
        >
          <AppIcon id={next} size={16} />
          {wasConnected ? "Reconnect" : "Connect"} {appName(next)}
        </GaiaButton>
      )}
    </>
  );
}
