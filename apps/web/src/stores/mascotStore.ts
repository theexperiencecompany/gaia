import { create } from "zustand";
import { devtools } from "zustand/middleware";

interface MascotStore {
  isCustomiserOpen: boolean;
  openCustomiser: () => void;
  closeCustomiser: () => void;
}

/** Whether the user asked to customise their GAIA. What it looks like lives on the current user. */
export const useMascotStore = create<MascotStore>()(
  devtools(
    (set) => ({
      isCustomiserOpen: false,
      openCustomiser: () =>
        set({ isCustomiserOpen: true }, false, "openCustomiser"),
      closeCustomiser: () =>
        set({ isCustomiserOpen: false }, false, "closeCustomiser"),
    }),
    { name: "mascot-store" },
  ),
);
