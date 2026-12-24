"use client";

import "../../../styles/app.css";

import dynamic from "next/dynamic";

// Client-only: the phone app hands the data in on window.
const EmbeddedMcpApp = dynamic(
  () => import("@/features/embed/EmbeddedMcpApp").then((m) => m.EmbeddedMcpApp),
  { ssr: false },
);

export default function EmbeddedMcpAppPage() {
  return <EmbeddedMcpApp />;
}
