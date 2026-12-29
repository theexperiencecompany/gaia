"use client";

import { clientLazy } from "@/lib/clientLazy";

export const CompactMarkdown = clientLazy(() =>
  import("@/components/ui/CompactMarkdown").then((m) => ({
    default: m.CompactMarkdown,
  })),
);
