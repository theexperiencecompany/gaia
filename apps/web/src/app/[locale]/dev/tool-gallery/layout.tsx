"use client";

import { TOOL_FIXTURES } from "@shared/chat/fixtures";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { JSX, ReactNode } from "react";

export default function ToolGalleryLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>): JSX.Element {
  const pathname = usePathname();
  const segments = pathname.split("/");
  const activeTool = segments[segments.length - 1];
  const isActive = (toolName: string) =>
    activeTool === toolName || pathname.endsWith(`/${toolName}`);

  return (
    <div className="flex h-full bg-page">
      <nav className="w-56 flex-shrink-0 overflow-y-auto border-r border-line py-4">
        <Link
          href="/dev/tool-gallery"
          className="mb-3 block px-4 text-3xs font-semibold uppercase tracking-widest text-ink-faint hover:text-ink-muted"
        >
          Tool Gallery
        </Link>
        {TOOL_FIXTURES.map((fixture) => (
          <Link
            key={fixture.toolName}
            href={`/dev/tool-gallery/${fixture.toolName}`}
            className={`block truncate px-4 py-1.5 text-sm transition-colors ${
              isActive(fixture.toolName)
                ? "bg-card font-medium text-ink"
                : "text-ink-muted hover:bg-tint hover:text-ink"
            }`}
          >
            {fixture.label}
          </Link>
        ))}
      </nav>
      {children}
    </div>
  );
}
