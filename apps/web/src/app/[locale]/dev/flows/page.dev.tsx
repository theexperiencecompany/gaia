"use client";

import dynamic from "next/dynamic";

/** The boards measure their screens in the browser. */
const Flows = dynamic(
  () =>
    import("@/features/tasks/dev/flows/Flows").then(({ Flows: Page }) => Page),
  { ssr: false },
);

export default function FlowsPage() {
  return <Flows />;
}
