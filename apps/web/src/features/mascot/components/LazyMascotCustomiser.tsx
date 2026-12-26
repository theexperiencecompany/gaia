"use client";

import { Spinner } from "@heroui/react";
import nextDynamic from "next/dynamic";
import ErrorBoundary from "@/components/shared/ErrorBoundary";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";

const loadCustomiser = () =>
  import("@/features/mascot/components/MascotCustomiser");

/** Ahead of its turn: what needs it asks again, and reports it if that fails too. */
const early = (load: Promise<unknown>) => void load.catch(() => undefined);

/** The living GAIA in it, whose own code would only ask for this once the customiser is drawn. */
function loadGaia() {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  early(import("@/features/mascot/components/MascotCanvas"));
  early(
    import("@/features/mascot/lib/prepareLook").then(({ startPlayer }) =>
      startPlayer(),
    ),
  );
}

/** Get everything it opens on, for when somebody is about to open it. */
export function preloadCustomiser() {
  loadGaia();
  early(loadCustomiser());
  early(
    import("@/features/mascot/lib/preloadFirstTiles").then(
      ({ preloadFirstTiles }) => preloadFirstTiles(),
    ),
  );
}

const MascotCustomiser = nextDynamic(
  () => {
    loadGaia();
    return loadCustomiser().then(
      ({ MascotCustomiser: Customiser }) => Customiser,
    );
  },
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
