"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { formatJsonLikeString, normalizeValue } from "@shared/utils";
import type { Components } from "streamdown";
import MarkdownRenderer from "@/features/chat/components/interface/MarkdownRenderer";

interface CompactMarkdownProps {
  content: unknown;
}

// Compact heading/list/spacing scale for the tool-output card only — GFM,
// tables, code, links, math all come from MarkdownRenderer (one pipeline).
// These win because Tailwind Typography uses :where() and ours merge last.
const COMPACT_COMPONENTS: Components = {
  h1: ({ children, ...props }) => (
    <h1
      className="mt-2 mb-1 text-base font-semibold text-ink first:mt-0"
      {...props}
    >
      {children}
    </h1>
  ),
  h2: ({ children, ...props }) => (
    <h2
      className="mt-2 mb-1 text-sm font-semibold text-ink first:mt-0"
      {...props}
    >
      {children}
    </h2>
  ),
  h3: ({ children, ...props }) => (
    <h3
      className="mt-1.5 mb-0.5 text-sm font-semibold text-ink first:mt-0"
      {...props}
    >
      {children}
    </h3>
  ),
  h4: ({ children, ...props }) => (
    <h4
      className="mt-1.5 mb-0.5 text-xs font-semibold text-ink-body first:mt-0"
      {...props}
    >
      {children}
    </h4>
  ),
  h5: ({ children, ...props }) => (
    <h5
      className="mt-1.5 mb-0.5 text-2xs font-semibold text-ink-muted first:mt-0"
      {...props}
    >
      {children}
    </h5>
  ),
  h6: ({ children, ...props }) => (
    <h6
      className="mt-1.5 mb-0.5 text-2xs font-medium uppercase tracking-wide text-ink-faint first:mt-0"
      {...props}
    >
      {children}
    </h6>
  ),
  p: ({ ...props }) => <p className="mb-1 last:mb-0" {...props} />,
  ul: ({ ...props }) => (
    <ul className="my-1 list-disc space-y-0.5 pl-4" {...props} />
  ),
  ol: ({ ...props }) => (
    <ol className="my-1 list-decimal space-y-0.5 pl-4" {...props} />
  ),
  li: ({ ...props }) => <li className="leading-snug" {...props} />,
};

/**
 * Compact display for structured data and markdown content in tool-output cards.
 * - Objects/Arrays or JSON-like strings: pretty-printed in a <pre>.
 * - Other strings: markdown via the shared MarkdownRenderer, scaled compact.
 */
export function CompactMarkdown({ content }: Readonly<CompactMarkdownProps>) {
  const { data, isStructured } = normalizeValue(content);

  // Structured data isn't markdown — keep the pretty-printed JSON view.
  if (isStructured) {
    const displayText =
      typeof data === "string"
        ? formatJsonLikeString(data)
        : JSON.stringify(data, null, 2);

    return (
      <pre
        className={surfaceVariants({
          tone: "inset",
          size: "sm",
          className:
            "max-h-60 overflow-y-auto text-xs text-ink-muted whitespace-pre-wrap wrap-break-word w-fit max-w-prose",
        })}
      >
        {displayText}
      </pre>
    );
  }

  return (
    <div
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        className: "max-h-60 overflow-y-auto w-fit max-w-prose",
      })}
    >
      <MarkdownRenderer
        content={String(data)}
        className="text-xs text-ink-muted leading-relaxed"
        hideCodeToolbar
        components={COMPACT_COMPONENTS}
      />
    </div>
  );
}
