import type { Mascot } from "@gaia/shared/api/generated";
import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import { useState } from "react";
import { toast } from "sonner-native";
import type { OnboardingPorts } from "../onboarding-ports.types";
import { WORDS } from "../words";

export interface Dressing {
  /** Their GAIA as it is kept. */
  own: Mascot;
  /** What it is trying on; null while the wardrobe is closed. */
  draft: Mascot | null;
  open: () => void;
  change: (mascot: Mascot) => void;
  /** Leaves it as it was. */
  close: () => void;
  /** Keeps what it has on. */
  done: () => void;
  /** Keeps it as it is, without the wardrobe. */
  keep: () => void;
}

/** Their GAIA while they make it their own. Nothing waits for the server to keep it. */
export function useDressing(
  { mascot, saveMascot }: Pick<OnboardingPorts, "mascot" | "saveMascot">,
  startsOpen: boolean,
): Dressing {
  const [own, setOwn] = useState<Mascot>(mascot ?? DEFAULT_MASCOT);
  const [draft, setDraft] = useState<Mascot | null>(startsOpen ? own : null);
  const save = (next: Mascot) => {
    setOwn(next);
    saveMascot(next).catch((error: unknown) => {
      console.warn("[onboarding] GAIA was not saved:", error);
      toast.error(WORDS.customise.failed);
    });
  };
  return {
    own,
    draft,
    open: () => setDraft(own),
    change: setDraft,
    close: () => setDraft(null),
    done: () => {
      if (draft) save({ ...draft, name: draft.name.trim() });
      setDraft(null);
    },
    keep: () => save(own),
  };
}
