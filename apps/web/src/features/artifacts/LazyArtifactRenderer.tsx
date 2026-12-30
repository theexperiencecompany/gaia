"use client";

import { Skeleton } from "@heroui/react";
import { clientLazy } from "@/lib/clientLazy";

/** The artifact renderer, loaded only on surfaces that show an artifact. */
export const LazyArtifactRenderer = clientLazy(
  () =>
    import("@/features/artifacts/openui/ArtifactRenderer").then((m) => ({
      default: m.ArtifactRenderer,
    })),
  <Skeleton className="h-64 w-full rounded-2xl" />,
);
