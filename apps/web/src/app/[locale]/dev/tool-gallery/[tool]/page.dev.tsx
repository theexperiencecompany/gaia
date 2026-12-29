"use client";

import { TOOL_FIXTURES } from "@shared/chat/fixtures";
import { useParams } from "next/navigation";
import type { JSX } from "react";
import ErrorBoundary from "@/components/shared/ErrorBoundary";
import { BashToolGallery } from "./BashToolGallery";
import GalleryToolCard from "./GalleryToolCard";

export default function ToolPage(): JSX.Element {
  const params = useParams();
  const toolName = params?.tool as string;
  const fixture = TOOL_FIXTURES.find((f) => f.toolName === toolName);

  if (!fixture) {
    return (
      <div className="flex-1 overflow-y-auto px-8 py-8">
        <p className="text-sm text-ink-faint">
          Unknown tool:{" "}
          <span className="font-mono text-ink-muted">{toolName}</span>
        </p>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto px-8 py-8">
      <div className="mb-6">
        <h1 className="text-xl font-semibold text-ink">{fixture.label}</h1>
        <p className="mt-1 text-xs text-ink-faint">
          <span className="font-mono">{fixture.toolName}</span>
          {" · "}
          {fixture.description}
        </p>
      </div>
      {fixture.toolName === "tool_calls_data" && <BashToolGallery />}
      <ErrorBoundary>
        <GalleryToolCard fixture={fixture} />
      </ErrorBoundary>
    </div>
  );
}
