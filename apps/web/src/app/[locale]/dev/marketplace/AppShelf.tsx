"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import type { AppEntry } from "../explore/myApps";
import TaskSection from "../tasks/TaskSection";
import { AppRow } from "./AppRow";

/** Rows a shelf shows before "Show all"; the rest open in place, below, so nothing above moves. */
const SHELF_ROWS = 12;

export function AppShelf({
  id,
  title,
  description,
  entries,
}: {
  id: string;
  title: string;
  description: string;
  entries: AppEntry[];
}) {
  const [isOpen, setIsOpen] = useState(false);
  if (entries.length === 0) return null;
  const shown = isOpen ? entries : entries.slice(0, SHELF_ROWS);
  return (
    <TaskSection
      id={id}
      title={title}
      count={entries.length}
      description={description}
    >
      <ul>
        {shown.map((entry) => (
          <AppRow key={entry.app.integrationId} entry={entry} />
        ))}
      </ul>
      {entries.length > SHELF_ROWS && (
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="faint"
          hoverTone="bright"
          inset="tight"
          aria-expanded={isOpen}
          onPress={() => setIsOpen((open) => !open)}
          className="mt-1 h-9 min-w-0 text-[13px]"
        >
          {isOpen ? "Show fewer" : `Show all ${entries.length}`}
        </GaiaButton>
      )}
    </TaskSection>
  );
}
