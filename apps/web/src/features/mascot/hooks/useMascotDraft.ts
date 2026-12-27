import type { Mascot } from "@shared/api/generated";
import { lookKey } from "@shared/mascot/composeLook";
import type { AccessorySlot } from "@shared/mascot/options";
import { surpriseLook } from "@shared/mascot/surpriseLook";
import { useMemo, useState } from "react";

/** A GAIA being made over: nothing is saved until the user says so. Until they change something it follows what is saved. */
export function useMascotDraft(saved: Mascot) {
  const [changed, setChanged] = useState<Mascot | null>(null);
  const draft = changed ?? saved;
  const name = draft.name.trim();
  // The same functions from one pick to the next, so only what a pick changes is drawn again.
  const changes = useMemo(() => {
    const setDraft = (change: (now: Mascot) => Mascot) =>
      setChanged((now) => change(now ?? saved));
    return {
      setName: (next: string) => setDraft((now) => ({ ...now, name: next })),
      setSkin: (skin: Mascot["skin"]) => setDraft((now) => ({ ...now, skin })),
      setEyeStyle: (eye_style: Mascot["eye_style"]) =>
        setDraft((now) => ({ ...now, eye_style })),
      /** Null is the colour of its skin. */
      setEyeColour: (eye_colour: Mascot["eye_colour"]) =>
        setDraft((now) => ({ ...now, eye_colour })),
      /** Put an accessory on, or take it off when it is already worn. */
      toggleAccessory: (slot: AccessorySlot, id: string) =>
        setDraft((now) => ({ ...now, [slot]: now[slot] === id ? null : id })),
      surprise: () =>
        setDraft((now) => ({ ...surpriseLook(now), name: now.name })),
      /** Back to what is saved. */
      undo: () => setChanged(null),
    };
  }, [saved]);

  return {
    ...changes,
    draft,
    /** What saving would store; null while it has no name. */
    ready: name ? { ...draft, name } : null,
    hasChanged:
      name !== saved.name || lookKey({ ...draft, name }) !== lookKey(saved),
  };
}

export type MascotDraft = ReturnType<typeof useMascotDraft>;
