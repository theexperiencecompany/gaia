"use client";

import { defineComponent } from "@openuidev/react-lang";
import { surfaceVariants } from "@shared/cards/surface";
import React from "react";
import type { z } from "zod";
import { clientLazy } from "@/lib/clientLazy";
import { textDocumentSchema } from "../promptSpecs";

// Schema lives in Node-safe `../promptSpecs`; the actual editor (tiptap,
// BubbleMenu) lives in `DocumentEditor.tsx`, loaded client-only via
// `clientLazy` to keep tiptap out of handler.mjs and dev initial compiles.

const TextDocumentEditor = clientLazy(
  () =>
    import("./DocumentEditor").then((m) => ({ default: m.TextDocumentView })),
  <div className={surfaceVariants({ className: "text-ink" })}>
    <div className={surfaceVariants({ tone: "inset", size: "sm" })}>
      <div className="h-32 animate-pulse rounded bg-tint" />
    </div>
  </div>,
);

// TextDocumentView stays file-private: this module's public surface is
// the `textDocumentDef` registration below. Exporting the component
// alongside that def breaks Fast Refresh (react-refresh/only-export-components).

function TextDocumentView(props: z.infer<typeof textDocumentSchema>) {
  return <TextDocumentEditor {...props} />;
}

export const textDocumentDef = defineComponent({
  name: "TextDocument",
  description:
    "Editable rich text document card with optional metadata fields. Use for email drafts, document brainstorming, reports, and letters. Never when sending a final email directly.",
  props: textDocumentSchema,
  component: ({ props }) => React.createElement(TextDocumentView, props),
});
