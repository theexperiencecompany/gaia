import type { Mascot } from "@gaia/shared/api/generated";
import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import Storage from "expo-sqlite/kv-store";
import { useSessionStore } from "@/lib/session";

const KEY = "gaia.mascot.last";

/** The GAIA this phone last showed, for before it knows who is using it. */
export function lastSeenMascot(): Mascot {
  const kept = Storage.getItemSync(KEY);
  return kept ? (JSON.parse(kept) as Mascot) : DEFAULT_MASCOT;
}

export const rememberMascot = (mascot: Mascot): void =>
  Storage.setItemSync(KEY, JSON.stringify(mascot));

// Someone who leaves takes their GAIA with them.
useSessionStore.subscribe(({ session }, { session: before }) => {
  if (before && before.user.id !== session?.user.id)
    Storage.removeItemSync(KEY);
});
