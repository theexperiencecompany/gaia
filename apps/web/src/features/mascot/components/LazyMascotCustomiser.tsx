"use client";

import { Spinner } from "@heroui/react";
import nextDynamic from "next/dynamic";

/** The customiser and all of GAIA's pictures, fetched only where it is shown. */
export const LazyMascotCustomiser = nextDynamic(
  () =>
    import("@/features/mascot/components/MascotCustomiser").then(
      ({ MascotCustomiser }) => MascotCustomiser,
    ),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-full items-center justify-center">
        <Spinner aria-label="Getting GAIA ready" />
      </div>
    ),
  },
);
