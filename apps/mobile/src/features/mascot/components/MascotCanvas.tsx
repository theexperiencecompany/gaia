import { figureBall, figureBox } from "@gaia/shared/mascot/figure";
import type { MascotLook } from "@gaia/shared/mascot/options";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import {
  Fit,
  type RiveFile,
  RiveView,
  type RiveViewRef,
  useViewModelInstance,
  type ViewModelInstance,
} from "@rive-app/react-native";
import { useEffect, useMemo, useState } from "react";
import { StyleSheet } from "react-native";
import { type SharedValue, useAnimatedReaction } from "react-native-reanimated";
import { scheduleOnRN } from "react-native-worklets";
import { MascotStage } from "../../../../modules/mascot";
import { useMascotFile } from "../hooks/useMascotFile";
import {
  ARTBOARD,
  createMascotPlayer,
  SETTINGS_MODEL,
  STATE_MACHINE,
} from "../lib/player";

/** Smooth to the eye, and half the work of a 120 Hz screen. */
const FRAME_RATE = 60;
const FAILED = "[mascot] GAIA did not come to life";

export interface Gaze {
  /** Each from -1 to 1 away from the middle; down is positive. */
  x: number;
  y: number;
}

export interface MascotCanvasProps {
  look: MascotLook;
  activity: MascotActivity;
  gaze?: Gaze;
  /** Its eyes moved by an animation, frame by frame; then `gaze` is not looked at. */
  eyes?: SharedValue<Gaze>;
  /** The ball's width in points. */
  size: number;
  /** Whether a finger on the ball reaches it: it looks, squeezes and spins. */
  isTouchable: boolean;
  onReady: () => void;
}

interface FigureProps extends MascotCanvasProps {
  file: RiveFile;
  settings: ViewModelInstance;
}

/** One GAIA with its settings: dressed before it is first drawn, so it never shows undressed. */
function Figure({
  file,
  settings,
  look,
  activity,
  gaze,
  eyes,
  size,
  isTouchable,
  onReady,
}: FigureProps) {
  const player = useMemo(() => createMascotPlayer(settings), [settings]);
  const [isDressed, setIsDressed] = useState(false);

  useEffect(() => {
    player
      .setLook(look)
      .then(() => setIsDressed(true))
      .catch((error: unknown) =>
        console.error("[mascot] a look did not load", error),
      );
  }, [player, look]);
  useEffect(() => player.setActivity(activity), [player, activity]);
  const { x, y } = gaze ?? { x: 0, y: 0 };
  useEffect(() => player.lookTowards(x, y), [player, x, y]);
  const { lookTowards } = player;
  useAnimatedReaction(
    () => eyes?.get(),
    (now, before) => {
      if (now && now !== before) scheduleOnRN(lookTowards, now.x, now.y);
    },
  );

  const onView = (view: RiveViewRef) => {
    view
      .awaitViewReady()
      .then((isReady) => {
        if (isReady) onReady();
      })
      .catch((error: unknown) => console.error(FAILED, error));
  };

  return (
    <MascotStage
      ball={figureBall(size)}
      pointerEvents={isTouchable ? "auto" : "none"}
      style={[styles.stage, figureBox(size)]}
    >
      {isDressed && (
        <RiveView
          file={file}
          artboardName={ARTBOARD}
          stateMachineName={STATE_MACHINE}
          dataBind={settings}
          fit={Fit.Contain}
          frameRate={FRAME_RATE}
          hybridRef={{ f: onView }}
          onError={({ message }) => console.error(FAILED, message)}
          style={StyleSheet.absoluteFill}
        />
      )}
    </MascotStage>
  );
}

/** GAIA alive. Nothing is drawn until it can be shown in its look. */
export function MascotCanvas(props: MascotCanvasProps) {
  const file = useMascotFile();
  const { instance, error } = useViewModelInstance(file, {
    async: true,
    viewModelName: SETTINGS_MODEL,
  });
  useEffect(() => {
    if (error) console.error(FAILED, error);
  }, [error]);
  if (!file || !instance) return null;
  return <Figure {...props} file={file} settings={instance} />;
}

const styles = StyleSheet.create({ stage: { position: "absolute" } });
