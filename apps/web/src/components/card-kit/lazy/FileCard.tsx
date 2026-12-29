"use client";

import { clientLazy } from "@/lib/clientLazy";

export const FileCard = clientLazy(() =>
  import("@/features/chat/components/files/FileCard").then((m) => ({
    default: m.FileCard,
  })),
);
