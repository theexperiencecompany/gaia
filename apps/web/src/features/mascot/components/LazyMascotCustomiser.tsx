"use client";

import { Spinner } from "@heroui/react";
import { useEffect, useState } from "react";
import ErrorBoundary from "@/components/shared/ErrorBoundary";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import {
  loadCustomiser,
  loadedCustomiser,
  loadGaia,
} from "@/features/mascot/lib/customiserCode";

/**
 * The customiser once its code is here, at once when it already is. Not next/dynamic: React keeps a
 * loading state up for 300 ms once it has shown one, and shows one even for code it already has.
 */
function LoadedCustomiser({ edit }: Readonly<{ edit: MascotDraft }>) {
  const [Shown, setShown] = useState(loadedCustomiser);
  const [failure, setFailure] = useState<Error>();
  useEffect(() => {
    if (Shown) return;
    loadGaia();
    loadCustomiser()
      .then((code) => setShown(() => code))
      .catch(setFailure);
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
