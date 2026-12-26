import type { AskGroup } from "@shared/api/generated";
import type { MascotLook } from "@shared/mascot/options";

/** What the page sorts tasks under: what waits for you by what you do about it, your own, and GAIA's. */
export type TaskCategory = AskGroup | "todos" | "gaia";

const dressed = (look: Omit<MascotLook, "eye_style">): MascotLook => ({
  eye_style: "smooth",
  ...look,
});

/** The GAIA each category has: its colour tells them apart, what it wears says what the category is. */
export const CATEGORY_LOOKS: Record<TaskCategory, MascotLook> = {
  // You are the boss here.
  decide: dressed({ skin: "violet", headwear: "crown" }),
  // On the line, ready to answer.
  reply: dressed({ skin: "mint", earwear: "studio-headphones" }),
  // Works on the road.
  fix: dressed({ skin: "coral", gag: "traffic-cone" }),
  // A carrier pigeon, sent once more.
  follow_up: dressed({ skin: "sky", gag: "pigeon" }),
  // Reads it with you.
  look: dressed({ skin: "sage", eyewear: "thick-frames" }),
  // A little sad about it.
  missed: dressed({ skin: "graphite", gag: "rain-cloud" }),
  todos: dressed({ skin: "sunshine", gag: "sticky-notes" }),
  // Something is cooking.
  gaia: dressed({ skin: "gaia", gag: "cooking-pot" }),
};
