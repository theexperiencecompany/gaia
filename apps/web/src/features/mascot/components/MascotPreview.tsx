import { Input, Label, TextField } from "@heroui/react";
import { ShuffleIcon, Undo02Icon } from "@icons";
import { MASCOT_NAME_MAX_LENGTH } from "@shared/mascot/options";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { Mascot } from "@/features/mascot/components/Mascot";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { useIsMobile } from "@/hooks/ui/useMobile";

const BALL_PX = 248;
/** On a phone the pictures to pick from need the room. */
const PHONE_BALL_PX = 112;

/** The GAIA being made over, alive, with its name and the quick changes. */
export function MascotPreview({
  edit,
  isAlive,
}: Readonly<{ edit: MascotDraft; isAlive: boolean }>) {
  const { draft } = edit;
  const isPhone = useIsMobile();
  return (
    <div className="flex shrink-0 flex-col items-center justify-center gap-3 lg:h-full lg:gap-5">
      {/* Room for hats above the ball, and for what hangs below it. */}
      <div className="pt-12 pb-2 md:pt-20 md:pb-6">
        <Mascot
          look={draft}
          isAlive={isAlive}
          size={isPhone ? PHONE_BALL_PX : BALL_PX}
          pokeLabel={`Say hi to ${draft.name || "GAIA"}`}
        />
      </div>
      <TextField
        value={draft.name}
        onChange={edit.setName}
        maxLength={MASCOT_NAME_MAX_LENGTH}
        className="w-full max-w-56"
      >
        <Label className="self-center max-md:sr-only">Name</Label>
        <Input
          placeholder="Give it a name"
          autoComplete="off"
          className={inputVariants({ className: "text-center" })}
        />
      </TextField>
      <div className="flex items-center justify-center gap-2">
        <GaiaButton variant="default-soft" size="sm" onPress={edit.surprise}>
          <ShuffleIcon className="size-4" />
          Surprise me
        </GaiaButton>
        <GaiaButton
          variant="default-soft"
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
