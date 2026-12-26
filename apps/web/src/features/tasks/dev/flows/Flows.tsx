"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { FlowBoard } from "@/features/tasks/dev/flows/FlowBoard";
import { StateBoard } from "@/features/tasks/dev/flows/StateBoard";

const VIEWS = [
  { id: "states", title: "What's weak or missing" },
  { id: "days", title: "Ten people's days" },
] as const;

/** Tasks laid out to judge: the gaps first, then the days they come from. */
export function Flows() {
  const [view, setView] = useState<(typeof VIEWS)[number]["id"]>("states");
  return (
    <div className="flex h-dvh flex-col bg-page">
      <nav className="flex shrink-0 gap-2 border-b border-line p-3">
        {VIEWS.map(({ id, title }) => (
          <GaiaButton
            key={id}
            size="sm"
            variant={id === view ? "primary" : "default-soft"}
            onPress={() => setView(id)}
          >
            {title}
          </GaiaButton>
        ))}
      </nav>
      <div className="min-h-0 flex-1">
        {view === "states" ? <StateBoard /> : <FlowBoard />}
      </div>
    </div>
  );
}
