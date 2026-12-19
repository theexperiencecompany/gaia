import { create } from "zustand";
import { devtools } from "zustand/middleware";

interface MaintenanceStore {
  /** The API answered 503 MAINTENANCE; the full-screen view stands until the page reloads. */
  active: boolean;
  activate: () => void;
}

export const useMaintenanceStore = create<MaintenanceStore>()(
  devtools(
    (set) => ({
      active: false,
      activate: () => set({ active: true }, false, "activate"),
    }),
    { name: "maintenance-store" },
  ),
);
