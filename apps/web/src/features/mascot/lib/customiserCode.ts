import type { MascotCustomiser } from "@/features/mascot/components/MascotCustomiser";

type Customiser = typeof MascotCustomiser;

let loaded: Customiser | undefined;

/** The customiser, when its code is already here. */
export const loadedCustomiser = () => loaded;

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

/** Load the customiser, and next to it what it opens on: its first tiles, and the living GAIA. */
export function openCustomiser(): Promise<Customiser> {
  loadGaia();
  early(
    import("@/features/mascot/lib/preloadFirstTiles").then(
      ({ preloadFirstTiles }) => preloadFirstTiles(),
    ),
  );
  return loadCustomiser();
}

/** The same, for when somebody is about to open it. */
export const preloadCustomiser = () => early(openCustomiser());
