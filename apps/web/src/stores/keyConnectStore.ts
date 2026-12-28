import type { MyIntegrationItem } from "@shared/api/generated";
import { create } from "zustand";
import { devtools } from "zustand/middleware";

interface KeyConnectStore {
  isOpen: boolean;
  /** Kept while the modal closes, so its content does not blank mid-animation. */
  integration: MyIntegrationItem | null;
  open: (integration: MyIntegrationItem) => void;
  close: () => void;
}

/**
 * The one key and sign-in modal of the signed-in app (KeyConnectModal): every
 * Connect button that cannot finish by itself opens it over whatever is on screen.
 */
export const useKeyConnectStore = create<KeyConnectStore>()(
  devtools(
    (set) => ({
      isOpen: false,
      integration: null,
      open: (integration) => set({ isOpen: true, integration }, false, "open"),
      close: () => set({ isOpen: false }, false, "close"),
    }),
    { name: "keyConnect-store" },
  ),
);
