import { DEFAULT_MASCOT } from "@shared/mascot/options";
import type { MascotActivity } from "@shared/mascot/state";
import { Mascot } from "@/features/mascot/components/Mascot";

/** The share of the round photo that GAIA itself fills. */
const BALL_SHARE = 0.84;

/** GAIA as the contact's photo, acting out what it is doing for you. */
export function ContactPhoto({
  size,
  activity,
}: Readonly<{ size: number; activity: MascotActivity }>) {
  return (
    <span
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        flexShrink: 0,
        width: size,
        height: size,
        borderRadius: 9999,
        background: "#D3EDFD",
      }}
    >
      <Mascot
        look={DEFAULT_MASCOT}
        size={size * BALL_SHARE}
        isAlive
        activity={activity}
      />
    </span>
  );
}
