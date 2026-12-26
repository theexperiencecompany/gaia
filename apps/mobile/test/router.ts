import { create } from "zustand";

/** Where the app is. expo-router's part, without the native screens it draws. */
export const useRoute = create<{ path: string; go: (path: string) => void }>(
  (set) => ({ path: "/", go: (path) => set({ path }) }),
);

/** What the address asks of the screen that is open, such as `?id=slack`. */
export const useParams = create<Record<string, string | undefined>>(() => ({}));

/** What the screen in front last asked of the navigator. */
export const screenOptions: { now: object | undefined } = { now: undefined };
