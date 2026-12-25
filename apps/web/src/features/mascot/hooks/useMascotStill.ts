import { useQuery } from "@tanstack/react-query";
import {
  DEFAULT_MASCOT,
  type MascotLook,
} from "@/features/mascot/config/mascot";
import { lookKey } from "@/features/mascot/utils/composeLook";

/** The plain GAIA, drawn ahead so a page never waits for one. */
const DEFAULT_STILL = "/images/mascot/still.webp";
const DEFAULT_KEY = lookKey(DEFAULT_MASCOT);

/**
 * Kept across reloads (QueryProvider), so a dressed GAIA is there from the first paint.
 * Count it up when the drawing changes, or browsers keep showing the old one.
 */
const MASCOT_STILL_QUERY = "mascot-still-3";

async function renderStill(look: MascotLook): Promise<string> {
  const { drawStill } = await import("@/features/mascot/lib/still");
  return drawStill(look);
}

/** A picture of a look standing still; undefined while one is drawn for the first time, or when none `isNeeded`. */
export function useMascotStill(
  look: MascotLook,
  isNeeded: boolean,
): string | undefined {
  const key = lookKey(look);
  const { data } = useQuery({
    queryKey: [MASCOT_STILL_QUERY, key],
    queryFn: () => renderStill(look),
    enabled: isNeeded && key !== DEFAULT_KEY,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: Number.POSITIVE_INFINITY,
  });
  if (!isNeeded) return undefined;
  return key === DEFAULT_KEY ? DEFAULT_STILL : data;
}
