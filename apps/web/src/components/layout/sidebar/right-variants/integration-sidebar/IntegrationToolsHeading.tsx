"use client";

import { Chip } from "@heroui/react";
import { Settings01Icon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";

interface IntegrationToolsHeadingProps {
  toolCount: number;
  isConnected: boolean;
  showToolsSkeleton: boolean;
  isSettling: boolean;
  /** The server's tool discovery failed, so no tools are coming. */
  setupFailed: boolean;
  onOpenPermissions: () => void;
}

const TOOLS_SETUP_FAILED =
  "Couldn't load this integration's tools. Try reconnecting it.";

/** The "Available tools" heading: the tool count and Permissions button, or a placeholder title while tools load. */
export function IntegrationToolsHeading({
  toolCount,
  isConnected,
  showToolsSkeleton,
  isSettling,
  setupFailed,
  onOpenPermissions,
}: Readonly<IntegrationToolsHeadingProps>) {
  if (showToolsSkeleton) {
    return (
      <h2 className="mt-3 text-sm font-medium text-zinc-300 relative right-1">
        {isSettling ? "Setting up tools" : "Available tools"}
      </h2>
    );
  }
  if (toolCount === 0) {
    if (!setupFailed) return null;
    return (
      <p className="mt-3 text-xs text-red-400 relative right-1">
        {TOOLS_SETUP_FAILED}
      </p>
    );
  }

  return (
    <div className="relative right-1 mt-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-medium text-zinc-300">Available tools</h2>
          {/* Sized off its own height so a one-digit count is a circle
              rather than the default pill, and longer counts grow. */}
          <Chip
            size="sm"
            variant="secondary"
            className={shapeVariants({
              shape: "pill",
              className: "h-5 min-w-5",
            })}
          >
            <Chip.Label className="text-xs">{toolCount}</Chip.Label>
          </Chip>
        </div>
        {isConnected && (
          <GaiaButton
            size="sm"
            variant="ghost"
            tone="muted"
            inset="tight"
            className="h-7 shrink-0 text-xs"
            onPress={onOpenPermissions}
          >
            <Settings01Icon className="size-3.5" />
            Permissions
          </GaiaButton>
        )}
      </div>
    </div>
  );
}
