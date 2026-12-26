"use client";

import { Spinner } from "@heroui/react";
import { useEffect, useState } from "react";
import ErrorBoundary from "@/components/shared/ErrorBoundary";
import type { MascotCustomiser } from "@/features/mascot/components/MascotCustomiser";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";

type Customiser = typeof MascotCustomiser;

let loaded: Customiser | undefined;

async function loadCustomiser(): Promise<Customiser> {
  const code = await import("@/features/mascot/components/MascotCustomiser");
  loaded = code.MascotCustomiser;
  return loaded;
}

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

/**
 * The customiser once its code is here, at once when it already is. Not next/dynamic: React keeps a
 * loading state up for 300 ms once it has shown one, and shows one even for code it already has.
 */
function LoadedCustomiser({ edit }: Readonly<{ edit: MascotDraft }>) {
  const [Shown, setShown] = useState(() => loaded);
  const [failure, setFailure] = useState<Error>();
  useEffect(() => {
    if (Shown) return;
    loadGaia();
    loadCustomiser().then((code) => setShown(() => code), setFailure);
  }, [Shown]);
  if (failure) throw failure;
  if (Shown) return <Shown edit={edit} />;
  return (
    <div className="flex h-full items-center justify-center">
      <Spinner aria-label="Getting GAIA ready" />
    </div>
  );
}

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
      <LoadedCustomiser edit={edit} />
    </ErrorBoundary>
  );
}
