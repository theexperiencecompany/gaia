"use client";

import { TOOL_FIXTURES } from "@shared/chat";
import dynamic from "next/dynamic";
import Link from "next/link";
import type { JSX } from "react";
import ErrorBoundary from "@/components/shared/ErrorBoundary";

// Email bodies are sanitized with the browser's DOM, so no card renders on the server.
const GalleryToolCard = dynamic(() => import("./[tool]/GalleryToolCard"), {
  ssr: false,
});

/** Every tool card on one page, in the width the chat gives it, to judge them against each other. */
export default function ToolGalleryPage(): JSX.Element {
  return (
    <div className="flex-1 overflow-y-auto px-8 py-8">
      <h1 className="mb-8 text-2xl font-semibold text-zinc-100">
        Tool Card Gallery
      </h1>
      <div className="flex w-full max-w-3xl flex-col gap-12">
        {TOOL_FIXTURES.map((fixture, index) => (
          <section key={fixture.toolName} id={fixture.toolName}>
            <Link
              href={`/dev/tool-gallery/${fixture.toolName}`}
              className="mb-3 block text-sm text-zinc-400 hover:text-zinc-200"
            >
              {index + 1}. {fixture.label}
            </Link>
            <ErrorBoundary>
              <GalleryToolCard fixture={fixture} />
            </ErrorBoundary>
          </section>
        ))}
      </div>
    </div>
  );
}
