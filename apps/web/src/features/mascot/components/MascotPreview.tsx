"use client";

import { Input, Label, TextField } from "@heroui/react";
import { ShuffleIcon, Undo02Icon } from "@icons";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { Mascot } from "@/features/mascot/components/Mascot";
import { MASCOT_NAME_MAX_LENGTH } from "@/features/mascot/config/mascot";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";

const PREVIEW_BALL_PX = 232;

/** The GAIA being made over, alive, with its name and the quick changes. */
export function MascotPreview({
  edit,
  canSurprise,
}: Readonly<{ edit: MascotDraft; canSurprise: boolean }>) {
  const { draft } = edit;
  return (
    <div className="flex flex-col items-center justify-center gap-5 py-2 lg:h-full">
      {/* Room above for hats, which reach past the ball. */}
      <div className="pt-26">
        <Mascot
          look={draft}
          size={PREVIEW_BALL_PX}
          isAlive
          pokeLabel={`Say hi to ${draft.name || "GAIA"}`}
        />
      </div>
      <TextField
        value={draft.name}
        onChange={edit.setName}
        maxLength={MASCOT_NAME_MAX_LENGTH}
        className="w-full max-w-56"
      >
        <Label className="self-center">Name</Label>
        <Input
          onFocus={(event) => event.currentTarget.select()}
          placeholder="Give it a name"
          autoComplete="off"
          className={inputVariants({
            variant: "translucent",
            className: "text-center",
          })}
        />
      </TextField>
      <div className="flex flex-wrap items-center justify-center gap-2">
        {canSurprise && (
          <GaiaButton variant="tertiary" size="sm" onPress={edit.surprise}>
            <ShuffleIcon className="size-4" />
            Surprise me
          </GaiaButton>
        )}
        <GaiaButton
          variant="tertiary"
          size="sm"
          isIconOnly
          aria-label="Undo changes"
          isDisabled={!edit.hasChanged}
          onPress={edit.undo}
        >
          <Undo02Icon className="size-4" />
        </GaiaButton>
      </div>
    </div>
  );
}
