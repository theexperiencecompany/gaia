"use client";

import { ArtifactRenderer } from "@/features/artifacts/openui/ArtifactRenderer";
import { useEmbedData, useReportedHeight } from "./embedApp";

/** An artifact, drawn for the phone app. */
export function EmbeddedArtifact() {
  const data = useEmbedData<"artifact">();
  const content = useReportedHeight();
  if (!data) return null;
  return (
    <main className="min-h-dvh bg-zinc-900">
      <div ref={content}>
        <ArtifactRenderer {...data} />
      </div>
    </main>
  );
}
