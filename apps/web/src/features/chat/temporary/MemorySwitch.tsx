"use client";

import { Switch } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { temporaryChats } from "@/features/chat/live/temporaryChat";

const LABEL = "Use my memories";

/** Whether the temporary chat about to start may use what GAIA knows about the user. */
export function MemorySwitch({ isOn }: Readonly<{ isOn: boolean }>) {
  return (
    <div
      className={surfaceVariants({
        className: "flex w-full items-center justify-between gap-6 text-left",
      })}
    >
      <div className="min-w-0">
        <p className="text-sm font-medium text-ink-strong">{LABEL}</p>
        <p className="text-sm text-ink-muted">
          {isOn
            ? "I'll use what I know about you, but learn nothing new."
            : "I'll only know your name and your instructions."}
        </p>
      </div>
      <Switch
        size="sm"
        aria-label={LABEL}
        isSelected={isOn}
        onChange={temporaryChats.setUsesMemory}
      >
        <Switch.Content>
          <Switch.Control>
            <Switch.Thumb />
          </Switch.Control>
        </Switch.Content>
      </Switch>
    </div>
  );
}
