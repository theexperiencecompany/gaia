"use client";

import { useRouter } from "next/navigation";
import { type ComponentType, useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { SCENES, type SceneId } from "@/features/not-found/config/scenes";
import { useStageScale } from "@/features/not-found/hooks/useStageScale";
import { pickScene } from "@/features/not-found/utils/pickScene";
import { BoxScene } from "./BoxScene";
import { MapScene } from "./MapScene";
import { PixelScene } from "./PixelScene";
import { PosterScene } from "./PosterScene";

const DRAWINGS: Readonly<Record<SceneId, ComponentType<{ scale: number }>>> = {
  box: BoxScene,
  map: MapScene,
  pixels: PixelScene,
  poster: PosterScene,
};
/** Where the words start, below the board's middle. */
const WORDS_Y = 216;

/** The 404 page: GAIA is the 0, in one of four scenes picked anew on each visit. */
export function NotFoundPage({ scene: given }: Readonly<{ scene?: SceneId }>) {
  const router = useRouter();
  const scale = useStageScale();
  const [picked, setPicked] = useState<SceneId | null>(null);
  // Picked in the browser: the page itself is built once for everybody.
  useEffect(() => setPicked(pickScene()), []);
  const scene = given ?? picked;

  if (!scene)
    return (
      <main className="h-dvh w-full bg-background">
        <h1 className="sr-only">Page not found</h1>
      </main>
    );

  const { title, description } = SCENES[scene];
  const Drawing = DRAWINGS[scene];
  return (
    <main
      className="relative h-dvh w-full overflow-hidden bg-(--page) text-foreground select-none"
      style={{
        "--page": `var(--scene-${scene}-page)`,
        "--ink": `var(--scene-${scene}-ink)`,
        "--trail": `var(--scene-${scene}-trail)`,
      }}
    >
      <Drawing scale={scale} />
      <div
        className="absolute inset-x-0 flex flex-col items-center px-6 text-center"
        style={{ top: `calc(50% + ${WORDS_Y * scale}px)` }}
      >
        <h1 className="title-section">
          <span className="sr-only">Page not found. </span>
          {title}
        </h1>
        <p className="mt-2 text-base text-ink-muted">{description}</p>
        <div className="mt-6 flex items-center gap-2">
          <LinkButton href="/" size="lg">
            Go home
          </LinkButton>
          <GaiaButton size="lg" variant="ghost" onPress={() => router.back()}>
            Go back
          </GaiaButton>
        </div>
      </div>
    </main>
  );
}
