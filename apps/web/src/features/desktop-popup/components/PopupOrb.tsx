"use client";

import { clientLazy } from "@/lib/clientLazy";
import type { PopupAgentState } from "../hooks/usePopupVoice";

const GaiaOrb = clientLazy(() => import("@/components/ui/orb/GaiaOrb"));

interface PopupOrbProps {
  state: PopupAgentState;
  className?: string;
}

/**
 * The popup's orb — GAIA's WebGL plasma sphere driven by the voice agent
 * state. No containing card: the canvas composites its own glow straight
 * onto the window's liquid glass.
 */
export default function PopupOrb({
  state,
  className,
}: Readonly<PopupOrbProps>) {
  return <GaiaOrb state={state} className={className ?? "size-40"} />;
}
