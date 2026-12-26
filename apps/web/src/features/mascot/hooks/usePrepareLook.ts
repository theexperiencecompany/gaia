import type { MascotLook } from "@shared/mascot/options";
import { useCallback, useEffect, useRef } from "react";
import { prepareLook } from "@/features/mascot/lib/prepareLook";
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
      // A GAIA that stands still wears the files themselves.
      if (isCalm) return;
      prepareLook({ ...lookRef.current, ...change }).catch(() => {
        // Picking it asks again, and reports it if that fails too.
      });
    },
    [isCalm],
  );
}
