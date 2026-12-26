"use client";

import dynamic from "next/dynamic";

/** The board measures its screens in the browser. */
const FlowBoard = dynamic(
  () =>
    import("@/features/tasks/dev/flows/FlowBoard").then(
      ({ FlowBoard: Board }) => Board,
    ),
  { ssr: false },
);

export default function FlowsPage() {
  return <FlowBoard />;
}
