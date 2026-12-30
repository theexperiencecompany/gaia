"use client";

import { Skeleton } from "@heroui/react";
import { clientLazy } from "@/lib/clientLazy";

/** Lazy: few replies carry one, and it brings recharts' wrappers with it. */
export const Chart = clientLazy(
  () => import("../Chart").then((m) => ({ default: m.Chart })),
  <Skeleton className="h-64 w-full rounded-2xl" />,
);
