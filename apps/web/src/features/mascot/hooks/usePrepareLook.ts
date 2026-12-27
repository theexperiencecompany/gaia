import type { MascotLook } from "@shared/mascot/options";
import { useCallback, useEffect, useRef } from "react";
import useMediaQuery from "@/hooks/ui/useMediaQuery";

/** Get ready for a change the pointer is about to make to a look; keeps its identity between renders. */
export function usePrepareLook(
  look: MascotLook,
): (change: Partial<MascotLook>) => void {
  const isCalm = useMediaQuery("(prefers-reduced-motion: reduce)");
  const lookRef = useRef(look);
  useEffect(() => {
    lookRef.current = look;
  });
  return useCallback(
    (change) => {
      // A GAIA that stands still wears the files themselves, and needs no player.
      if (isCalm) return;
      const next = { ...lookRef.current, ...change };
      import("@/features/mascot/lib/prepareLook")
        .then(({ prepareLook }) => prepareLook(next))
        .catch(() => {
          // Picking it asks again, and reports it if that fails too.
        });
    },
    [isCalm],
  );
}
