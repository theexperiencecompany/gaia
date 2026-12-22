"use client";

import type { Mascot } from "@shared/api/generated";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useCurrentUserIsFresh } from "@/features/auth/hooks/useCurrentUser";
import { MascotCustomiser } from "@/features/mascot/components/MascotCustomiser";
import { useMascot, useSaveMascot } from "@/features/mascot/hooks/useMascot";
import { useMascotDraft } from "@/features/mascot/hooks/useMascotDraft";

/** Settings, Your GAIA: its name and look. */
export function MascotSettings() {
  const saved = useMascot();
  // A makeover starts from what is saved, not from what this browser remembers of it.
  if (!useCurrentUserIsFresh()) return null;
  return <SavedMascotSettings saved={saved} />;
}

function SavedMascotSettings({ saved }: Readonly<{ saved: Mascot }>) {
  const { mutate: save, isPending } = useSaveMascot();
  const edit = useMascotDraft(saved);
  const { ready, hasChanged } = edit;

  return (
    <div className="w-full space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-lg font-medium text-white">Your GAIA</h1>
          <p className="mt-1 text-sm text-zinc-500">
            Its name and look, everywhere you chat with it.
          </p>
        </div>
        <GaiaButton
          size="sm"
          isDisabled={!ready || !hasChanged}
          isPending={isPending}
          onPress={() => {
            if (ready) save(ready);
          }}
        >
          Save
        </GaiaButton>
      </div>
      <MascotCustomiser edit={edit} isPage />
    </div>
  );
}
