import {
  accessoriesIn,
  accessoryThumb,
  skinThumb,
} from "@shared/mascot/composeLook";
import { ACCESSORY_SLOTS, SKIN_GROUPS } from "@shared/mascot/options";
import { preloadTiles } from "@/features/mascot/components/LookTile";

/** The pictures the customiser opens on, before anything in it is scrolled or folded. */
export function preloadFirstTiles() {
  const [{ slot }] = ACCESSORY_SLOTS;
  const [{ skins }] = SKIN_GROUPS;
  preloadTiles([
    ...Object.keys(accessoriesIn(slot)).map((id) => accessoryThumb(slot, id)),
    ...skins.map(skinThumb),
  ]);
}
