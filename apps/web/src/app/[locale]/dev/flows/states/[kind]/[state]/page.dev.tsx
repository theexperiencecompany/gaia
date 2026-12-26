"use client";

import { notFound, useParams } from "next/navigation";

import { StateScreen } from "@/features/tasks/dev/flows/StateScreen";
import { CELLS } from "@/features/tasks/dev/flows/states";

/** One state's screen by itself, to open as a frame in a design tool. */
export default function StatePage() {
  const { kind, state } = useParams<{ kind: string; state: string }>();
  const shows = CELLS.find(
    (cell) => cell.kind === kind && cell.state === state,
  )?.shows;
  if (!shows) notFound();
  return <StateScreen shows={shows} />;
}
