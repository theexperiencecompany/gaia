"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import type { AppEntry } from "../myApps";

/** How many of your apps show before "N more"; ones needing you always lead. */
const SHOWN = 8;

/**
 * Your connected apps as one quiet line of buttons; picking one narrows Explore to it.
 * An app that needs you (signed out, half-added) is amber and comes first.
 */
export function YourApps({
  yours,
  onPick,
}: {
  yours: AppEntry[];
  onPick: (integrationId: string) => void;
}) {
  const [isOpen, setIsOpen] = useState(false);
  if (yours.length === 0) return null;
  const shown = isOpen ? yours : yours.slice(0, SHOWN);
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="mr-1 text-[13px] text-zinc-500">Your apps</span>
      {shown.map((entry) => {
        const needsYou =
          entry.status === "expired" || entry.status === "pending";
        return (
          <GaiaButton
            key={entry.app.integrationId}
            size="sm"
            variant={needsYou ? "warning-soft" : "default-soft"}
            inset="tight"
            onPress={() => onPick(entry.app.integrationId)}
            className="h-8 min-w-0 gap-1.5 text-[13px]"
          >
            <IntegrationIcon
              integrationId={entry.app.integrationId}
              iconUrl={entry.app.iconUrl}
              category={entry.app.category}
              size={16}
            />
            {entry.app.name}
          </GaiaButton>
        );
      })}
      {yours.length > SHOWN && (
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="faint"
          hoverTone="bright"
          inset="tight"
          aria-expanded={isOpen}
          onPress={() => setIsOpen((open) => !open)}
          className="h-8 min-w-0 text-[13px]"
        >
          {isOpen ? "Fewer" : `${yours.length - SHOWN} more`}
        </GaiaButton>
      )}
    </div>
  );
}
