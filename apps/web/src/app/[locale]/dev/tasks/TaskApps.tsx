"use client";

import { Tooltip } from "@heroui/react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";
import { appName } from "../marketplace/appModel";
import { AppIcon } from "./AppIcon";
import { isRepeating, type Task } from "./taskModel";

/** An app's logo, named on hover. */
function AppLogo({ id }: { id: string }) {
  const name = appName(id);
  return (
    <Tooltip delay={200}>
      <Tooltip.Trigger
        aria-label={name}
        render={(props) => <span {...props} className="flex" />}
      >
        <AppIcon id={id} size={16} />
      </Tooltip.Trigger>
      <Tooltip.Content placement="top">{name}</Tooltip.Content>
    </Tooltip>
  );
}

/**
 * The apps GAIA uses for this task (integration_ids), as their logos. One that is
 * not connected turns into the action that connects it; a task the lost connection
 * paused runs again after.
 */
export default function TaskApps({
  task,
  update,
  layout,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
  layout: "lines" | "chips";
}) {
  const missing = task.disconnected ?? [];
  // The app whose event starts it is already the first thing on the When line.
  const connected = task.integrations.filter(
    (id) => !missing.includes(id) && id !== task.when.app,
  );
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
    <div
      className={cn(
        "flex min-w-0 items-center gap-3",
        layout === "chips"
          ? "h-8 rounded-full bg-default-soft px-3"
          : "h-9 text-sm text-zinc-400",
      )}
    >
      {connected.map((id) => (
        <AppLogo key={id} id={id} />
      ))}
      {connected.length === 1 && layout === "lines" && !next && (
        <span>{appName(connected[0])}</span>
      )}
      {next && (
        <GaiaButton
          size="sm"
          variant="warning-soft"
          inset="tight"
          onPress={connect}
          className="h-7 min-w-0 gap-1.5 text-[13px]"
        >
          <AppIcon id={next} size={16} />
          {wasConnected ? "Reconnect" : "Connect"} {appName(next)}
        </GaiaButton>
      )}
    </div>
  );
}
