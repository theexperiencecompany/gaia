"use client";

import { PencilEdit02Icon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MyMascot } from "@/features/mascot/components/MyMascot";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { useMascotStore } from "@/stores/mascotStore";

const GREETING_BALL_PX = 64;

/** The user's GAIA beside the greeting of a new chat, with a pencil to change it. */
export function GreetingMascot() {
  const { name } = useMascot();
  const openCustomiser = useMascotStore((state) => state.openCustomiser);
  return (
    <div className="group relative">
      <MyMascot size={GREETING_BALL_PX} isAlive />
      {/* Shown on hover or focus; a touch screen has no hover, so there it stays. */}
      <div className="absolute -right-3 -bottom-2 opacity-0 transition-opacity duration-150 group-focus-within:opacity-100 group-hover:opacity-100 pointer-coarse:opacity-100">
        <GaiaButton
          variant="default-solid"
          size="sm"
          shape="pill"
          isIconOnly
          aria-label={`Customise ${name}`}
          onPress={openCustomiser}
        >
          <PencilEdit02Icon className="size-4" />
        </GaiaButton>
      </div>
    </div>
  );
}
