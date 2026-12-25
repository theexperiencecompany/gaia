"use client";

import type { Mascot } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useCurrentUserIsFresh } from "@/features/auth/hooks/useCurrentUser";
import { LazyMascotCustomiser } from "@/features/mascot/components/LazyMascotCustomiser";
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
    <div className="mx-auto flex h-[calc(100dvh-7rem)] max-h-[48rem] w-full max-lg:min-h-[42rem] max-w-6xl flex-col gap-4">
      <div className="flex shrink-0 items-start justify-between gap-4">
        <div>
          <h1 className="text-lg font-medium text-ink-strong">Your GAIA</h1>
          <p className="mt-1 text-sm text-ink-faint">Its name and look.</p>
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
      <div
        className={surfaceVariants({
          tone: "panel",
          className: "min-h-0 flex-1",
        })}
      >
        <LazyMascotCustomiser edit={edit} />
      </div>
    </div>
  );
}
