"use client";

import { clientLazy } from "@/lib/clientLazy";

export const Markdown = clientLazy(
  () => import("@/features/chat/components/interface/MarkdownRenderer"),
);
