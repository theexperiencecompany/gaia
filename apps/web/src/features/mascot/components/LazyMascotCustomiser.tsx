"use client";

import { Spinner } from "@heroui/react";
import nextDynamic from "next/dynamic";
import ErrorBoundary from "@/components/shared/ErrorBoundary";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";

const MascotCustomiser = nextDynamic(
  () =>
    import("@/features/mascot/components/MascotCustomiser").then(
      ({ MascotCustomiser: Customiser }) => Customiser,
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

/** The customiser and all of GAIA's pictures, fetched only where it is shown. When it breaks, what is around it still works. */
export function LazyMascotCustomiser({
  edit,
}: Readonly<{ edit: MascotDraft }>) {
  return (
    <ErrorBoundary
      scope="mascot-customiser"
      fallback={
        <p className="flex h-full items-center justify-center text-center text-ink-muted text-sm">
          GAIA's wardrobe didn't load. Reload the page to try again.
        </p>
      }
    >
      <MascotCustomiser edit={edit} />
    </ErrorBoundary>
  );
}
