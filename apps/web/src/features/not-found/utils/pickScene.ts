import { SCENE_IDS, type SceneId } from "@/features/not-found/config/scenes";

const LAST_SCENE_KEY = "gaia-404-scene";

/** Any scene but the one this tab showed last. */
export function pickScene(): SceneId {
  let last: string | null = null;
  try {
    last = sessionStorage.getItem(LAST_SCENE_KEY);
  } catch {
    // Storage can be blocked; then a scene may come twice in a row.
  }
  const others = SCENE_IDS.filter((id) => id !== last);
  const scene = others[Math.floor(Math.random() * others.length)];
  try {
    sessionStorage.setItem(LAST_SCENE_KEY, scene);
  } catch {
    // As above.
  }
  return scene;
}
