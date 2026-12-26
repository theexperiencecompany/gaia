import type { BadgeText } from "@gaia/shared/mascot/nameBadge";
import { NativeModule, requireNativeModule, requireNativeView } from "expo";
import type { ViewProps } from "react-native";

declare class MascotNativeModule extends NativeModule {
  /** Stack pictures into one square file, bottom first, and give its address; the same key is drawn once. */
  flatten(
    key: string,
    pictures: readonly string[],
    pixels: number,
    name: BadgeText | null,
  ): Promise<string>;
  /** What the app holds in memory, in bytes. */
  memoryInUse(): number;
}

export const mascotNative = requireNativeModule<MascotNativeModule>("Mascot");

interface MascotStageProps extends ViewProps {
  /** Where the ball is, in points: only it takes touches. */
  ball: { x: number; y: number; radius: number };
}

/** The room GAIA is drawn in. */
export const MascotStage = requireNativeView<MascotStageProps>(
  "Mascot",
  "MascotStage",
);
