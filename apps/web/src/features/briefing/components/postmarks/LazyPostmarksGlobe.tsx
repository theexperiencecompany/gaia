"use client";

import { Skeleton } from "@heroui/react";
import { clientLazy } from "@/lib/clientLazy";

/**
 * maplibre is browser-only, and the globe is the heaviest thing on its page:
 * it loads on the client, after the copy and the album have painted.
 */
export const PostmarksGlobe = clientLazy(
  () =>
    import("./PostmarksGlobe").then((module) => ({
      default: module.PostmarksGlobe,
    })),
  <Skeleton className="h-full w-full" />,
);
