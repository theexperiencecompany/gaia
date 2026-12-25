/**
 * `customise` stage: the user makes GAIA their own before the plans, starting from
 * the one they already have (made on the phone, or kept through a restart).
 * Saving moves on once the server has it, so a failure leaves the look on screen;
 * skipping saves nothing.
 */

"use client";

import { surfaceVariants } from "@shared/cards/surface";
import type { Action } from "@shared/onboarding/state/types";
import * as m from "motion/react-m";
import type { Dispatch } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LazyMascotCustomiser } from "@/features/mascot/components/LazyMascotCustomiser";
import { useMascot, useSaveMascot } from "@/features/mascot/hooks/useMascot";
import { useMascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { MOTION_FADE_UP } from "../../constants/motion";

export function Customise({
  dispatch,
}: Readonly<{ dispatch: Dispatch<Action> }>) {
  const edit = useMascotDraft(useMascot());
  const { mutate: save, isPending } = useSaveMascot();
  const { ready } = edit;
  const moveOn = () => dispatch({ type: "mascotChosen" });

  return (
    <m.section
      aria-labelledby="customise-title"
      className={surfaceVariants({
        tone: "panel",
        size: "lg",
        className:
          "flex h-[calc(100dvh-5.5rem)] max-h-[46rem] flex-col gap-4 max-lg:min-h-[42rem]",
      })}
      {...MOTION_FADE_UP}
    >
      <header className="shrink-0">
        <h1
          id="customise-title"
          className="text-xl font-medium text-ink-strong"
        >
          Meet your GAIA
        </h1>
        <p className="mt-1 text-sm text-ink-muted">
          Give it a name and a look. You can change both whenever you like.
        </p>
      </header>
      <div className="min-h-0 flex-1">
        <LazyMascotCustomiser edit={edit} />
      </div>
      <footer className="flex shrink-0 justify-end gap-2">
        <GaiaButton variant="ghost" isDisabled={isPending} onPress={moveOn}>
          Skip for now
        </GaiaButton>
        <GaiaButton
          isDisabled={!ready}
          isPending={isPending}
          onPress={() => {
            if (ready) save(ready, { onSuccess: moveOn });
          }}
        >
          Save
        </GaiaButton>
      </footer>
    </m.section>
  );
}
