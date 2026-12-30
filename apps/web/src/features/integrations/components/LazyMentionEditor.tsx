"use client";

import { clientLazy } from "@/lib/clientLazy";
import { whenIdle } from "@/lib/idle";

const loadMentionEditor = () =>
  import("./MentionEditor").then((module) => ({
    default: module.MentionEditor,
  }));

/** Fetch the editor chunk this long after load at the latest, so a modal opened later finds it ready. */
const PREFETCH_TIMEOUT_MS = 4000;

// tiptap + prosemirror (~90 KB gzip) stay out of the route's initial JS;
// skip speculative warm-up in dev so Turbopack doesn't compile tiptap at idle.
if (typeof window !== "undefined" && process.env.NODE_ENV !== "development") {
  // Only the warm-up logs and drops a failed fetch; opening the editor loads it again and fails loud.
  whenIdle(
    () =>
      loadMentionEditor().catch((error: unknown) =>
        console.error("Prefetching the mention editor chunk failed", error),
      ),
    {
      timeoutMs: PREFETCH_TIMEOUT_MS,
      fallbackDelayMs: PREFETCH_TIMEOUT_MS,
    },
  );
}

/** MentionEditor, loaded off the critical path; only modals render it. */
export const LazyMentionEditor = clientLazy(loadMentionEditor);
