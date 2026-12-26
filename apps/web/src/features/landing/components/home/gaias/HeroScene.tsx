"use client";

import { useRef } from "react";
import { AppIcon } from "@/features/landing/components/home/gaias/AppIcon";
import { GaiaOrb } from "@/features/landing/components/home/gaias/GaiaOrb";
import {
  COMPUTER,
  type Depth,
  type InScene,
  PHONE,
  type Scene,
  TABLET,
} from "@/features/landing/components/home/gaias/sceneItems";
import { useParallax } from "@/features/landing/components/home/gaias/useParallax";
import { cn } from "@/lib/utils";

/** Back to front. Size, blur and light all say the same thing about how far away something is. */
const DEPTHS: readonly Depth[] = ["far", "mid", "near"];
const DIM: Record<Depth, string> = {
  far: "opacity-50",
  mid: "opacity-80",
  near: "",
};
/** For the one or two GAIAs back there; an app's own picture is soft already. */
const HAZE: Record<Depth, string> = {
  far: "blur-far",
  mid: "blur-mid",
  near: "",
};
/** How far a layer slides, in pixels, as the pointer goes from one side of the window to the other. */
const DRIFT: Record<Depth, number> = { far: 5, mid: 14, near: 30 };
const SCENES = [
  { id: "phone", scene: PHONE, shows: "sm:hidden" },
  { id: "tablet", scene: TABLET, shows: "max-sm:hidden xl:hidden" },
  { id: "computer", scene: COMPUTER, shows: "max-xl:hidden" },
] as const;

/** How many things hang in the layers behind this one, so counting goes on from there. */
const behind = (scene: Scene, layer: number) =>
  DEPTHS.slice(0, layer).reduce((sum, depth) => sum + scene[depth].length, 0);

/** Further out than this there is only room on a wide screen. */
const WIDE_ONLY = 768;

interface InPlaceProps {
  item: InScene;
  depth: Depth;
  /** Counts through the scene, so nothing in it drifts or looks like its neighbour. */
  turn: number;
}

/** One app or GAIA, hanging in the air at its depth; pointed at, it comes into focus. */
function InPlace({
  item: { app, x, y, size, tilt },
  depth,
  turn,
}: Readonly<InPlaceProps>) {
  return (
    <div
      className={cn(
        "absolute animate-home-float motion-reduce:animate-none",
        Math.abs(x) > WIDE_ONLY && "max-2xl:hidden",
      )}
      style={{
        top: y - size / 2,
        left: `calc(50% + ${x - size / 2}px)`,
        width: size,
        height: size,
        animationDelay: `${turn * -1.7}s`,
      }}
    >
      <div
        className={cn(
          "pointer-events-auto transition-[filter,opacity] duration-200 hover:opacity-100 hover:blur-none has-focus-visible:opacity-100 has-focus-visible:blur-none",
          DIM[depth],
          !app && HAZE[depth],
        )}
        style={{ rotate: `${tilt}deg` }}
      >
        {app ? (
          <AppIcon
            app={app}
            size={size}
            turn={turn}
            softness={depth === "near" ? undefined : depth}
          />
        ) : (
          <GaiaOrb turn={turn} size={size} />
        )}
      </div>
    </div>
  );
}

/** Apps and GAIAs around the headline in three layers, which slide past each other as the pointer moves. */
export function HeroScene() {
  const sceneRef = useRef<HTMLDivElement>(null);
  useParallax(sceneRef);
  return (
    <div ref={sceneRef} className="pointer-events-none absolute inset-0">
      {SCENES.map(({ id, scene, shows }) =>
        DEPTHS.map((depth, layer) => (
          <div
            key={`${id} ${depth}`}
            data-drift={DRIFT[depth]}
            className={cn(
              "absolute inset-x-0 top-0 transition-transform duration-700 ease-out",
              shows,
            )}
          >
            {scene[depth].map((item, index) => (
              <InPlace
                key={`${item.x},${item.y}`}
                item={item}
                depth={depth}
                turn={behind(scene, layer) + index}
              />
            ))}
          </div>
        )),
      )}
    </div>
  );
}
