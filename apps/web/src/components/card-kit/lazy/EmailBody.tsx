"use client";

import { clientLazy } from "@/lib/clientLazy";

export const EmailBody = clientLazy(() =>
  import("../EmailBody").then((m) => ({ default: m.EmailBody })),
);
