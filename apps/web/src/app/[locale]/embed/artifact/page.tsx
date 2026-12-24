"use client";

import "../../../styles/app.css";

import dynamic from "next/dynamic";

// Client-only: the phone app hands the data in on window.
const EmbeddedArtifact = dynamic(
  () =>
    import("@/features/embed/EmbeddedArtifact").then((m) => m.EmbeddedArtifact),
  { ssr: false },
);

export default function EmbeddedArtifactPage() {
  return <EmbeddedArtifact />;
}
