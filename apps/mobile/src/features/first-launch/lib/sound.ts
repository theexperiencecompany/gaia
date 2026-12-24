import {
  type AudioPlayer,
  createAudioPlayer,
  setAudioModeAsync,
} from "expo-audio";
import { AppState } from "react-native";

const MUSIC = require("@/assets/sounds/dream.m4a");
const TOUCHES = {
  tap: require("@/assets/sounds/tap.m4a"),
  next: require("@/assets/sounds/next.m4a"),
  done: require("@/assets/sounds/done.m4a"),
} as const;
export type Touch = keyof typeof TOUCHES;

/** The small sounds are recorded in D; the music is in F. */
const TUNE = 3;
const MUSIC_VOLUME = 0.7;
const FADE_STEP_MS = 50;
/** The picture does not wait longer than this for the music. */
const PATIENCE_MS = 700;

let isMuted = false;
let music: AudioPlayer | null = null;
let fading: ReturnType<typeof setInterval> | undefined;
const touches = new Map<Touch, AudioPlayer>();

/** Sound is never worth a screen: without it the opening is only silent. */
function quietly(play: () => void): void {
  try {
    play();
  } catch (error) {
    console.warn("[first-launch] a sound did not play:", error);
  }
}

/** Beside whatever they are already listening to, and silent when their phone is. */
const joinTheRoom = () =>
  setAudioModeAsync({
    playsInSilentMode: false,
    interruptionMode: "mixWithOthers",
    shouldPlayInBackground: false,
  });

export function stopMusic(): void {
  clearInterval(fading);
  const player = music;
  music = null;
  if (player) quietly(() => player.remove());
}

// The system pauses it and would bring it back with the app; once they have left, it is over.
AppState.addEventListener("change", (state) => {
  if (state === "background") stopMusic();
});

const isLoaded = (player: AudioPlayer) =>
  new Promise<void>((resolve) => {
    if (player.isLoaded) {
      resolve();
      return;
    }
    const heard = player.addListener("playbackStatusUpdate", (status) => {
      if (status.isLoaded) finish();
    });
    const timer = setTimeout(() => finish(), PATIENCE_MS);
    const finish = () => {
      clearTimeout(timer);
      heard.remove();
      resolve();
    };
  });

/** Get the music ready, so the picture and the sound start together. It plays once and ends by itself. */
export async function loadMusic(): Promise<void> {
  stopMusic();
  try {
    await joinTheRoom();
    const player = createAudioPlayer(MUSIC);
    music = player;
    player.volume = isMuted ? 0 : MUSIC_VOLUME;
    player.addListener("playbackStatusUpdate", ({ didJustFinish }) => {
      if (didJustFinish && music === player) stopMusic();
    });
    await isLoaded(player);
  } catch (error) {
    console.warn("[first-launch] the music did not load:", error);
  }
}

/** Play from a moment of the opening. */
export function playMusic(from = 0): void {
  const player = music;
  if (!player) return;
  if (from === 0) quietly(() => player.play());
  else
    player
      .seekTo(from)
      .then(() => {
        if (music === player) player.play();
      })
      .catch((error: unknown) =>
        console.warn("[first-launch] the music did not move on:", error),
      );
}

/** Which second of the music is heard now; null while there is none. */
export const musicTime = (): number | null =>
  music?.playing ? music.currentTime : null;

export function fadeOutMusic(ms = 4000): void {
  clearInterval(fading);
  const player = music;
  if (!player) return;
  const by = (player.volume * FADE_STEP_MS) / ms;
  fading = setInterval(() => {
    const left = player.volume - by;
    if (left <= 0) stopMusic();
    else player.volume = left;
  }, FADE_STEP_MS);
}

export const isSoundMuted = (): boolean => isMuted;

export function setMuted(shouldMute: boolean): void {
  isMuted = shouldMute;
  const player = music;
  if (player)
    quietly(() => {
      player.volume = shouldMute ? 0 : MUSIC_VOLUME;
    });
}

/** One small sound, so many semitones up from its first note. */
export function playTouch(name: Touch, semitones: number, volume: number) {
  if (isMuted) return;
  quietly(() => {
    const player = touches.get(name) ?? createAudioPlayer(TOUCHES[name]);
    touches.set(name, player);
    player.volume = volume;
    player.shouldCorrectPitch = false;
    player.setPlaybackRate(2 ** ((semitones + TUNE) / 12));
    player
      .seekTo(0)
      .then(() => player.play())
      .catch((error: unknown) =>
        console.warn("[first-launch] a sound did not play:", error),
      );
  });
}

/** The small sounds play by themselves on later visits too, by the same manners. */
export function prepareTouches(): void {
  joinTheRoom().catch((error: unknown) =>
    console.warn("[first-launch] sound is not available:", error),
  );
}
