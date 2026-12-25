import {
  type AudioPlayer,
  createAudioPlayer,
  setAudioModeAsync,
} from "expo-audio";
import { useSyncExternalStore } from "react";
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
/**
 * Seconds of the music. From 15.6 it breathes out by itself, and at 17.8 it would swell again.
 */
export const MUSIC_ENDS = { fadesFrom: 12.5, at: 16.5 } as const;
/** Played again, the last round's music gives way this quickly instead of being cut off. */
const GIVES_WAY_MS = 350;

interface Music {
  player: AudioPlayer;
  /** How far it has faded, from 1 down to 0. */
  gain: number;
  fading?: ReturnType<typeof setInterval>;
}

let isMuted = false;
let music: Music | null = null;
const listeners = new Set<() => void>();

function setMusic(next: Music | null): void {
  music = next;
  for (const tell of listeners) tell();
}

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

function tuneVolume({ player, gain }: Music): void {
  quietly(() => {
    player.volume = isMuted ? 0 : MUSIC_VOLUME * gain;
  });
}

export function stopMusic(): void {
  if (!music) return;
  const { player, fading } = music;
  clearInterval(fading);
  setMusic(null);
  quietly(() => player.remove());
}

/** The music that plays fades out by itself, and leaves its place to the next at once. */
function giveWay(): void {
  const old = music;
  if (!old) return;
  clearInterval(old.fading);
  setMusic(null);
  const by = (old.gain * FADE_STEP_MS) / GIVES_WAY_MS;
  const fading = setInterval(() => {
    old.gain -= by;
    if (old.gain > 0) {
      tuneVolume(old);
      return;
    }
    clearInterval(fading);
    quietly(() => old.player.remove());
  }, FADE_STEP_MS);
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
  giveWay();
  try {
    await joinTheRoom();
    prepareTouches();
    const player = createAudioPlayer(MUSIC);
    const mine: Music = { player, gain: 1 };
    setMusic(mine);
    tuneVolume(mine);
    player.addListener("playbackStatusUpdate", ({ currentTime }) => {
      if (music === mine && currentTime >= MUSIC_ENDS.fadesFrom)
        fadeOutMusic((MUSIC_ENDS.at - currentTime) * 1000);
    });
    await isLoaded(player);
  } catch (error) {
    console.warn("[first-launch] the music did not load:", error);
  }
}

/** Play from a moment of the opening. */
export function playMusic(from = 0): void {
  if (!music) return;
  const { player } = music;
  if (from === 0) quietly(() => player.play());
  else
    player
      .seekTo(from)
      .then(() => {
        if (music?.player === player) player.play();
      })
      .catch((error: unknown) =>
        console.warn("[first-launch] the music did not move on:", error),
      );
}

/** Which second of the music is heard now; null while there is none. */
export const musicTime = (): number | null =>
  music?.player.playing ? music.player.currentTime : null;

/** One that is on its way out already goes on as it was. */
export function fadeOutMusic(ms = 4000): void {
  const mine = music;
  if (!mine || mine.fading) return;
  const by = FADE_STEP_MS / Math.max(FADE_STEP_MS, ms);
  mine.fading = setInterval(() => {
    mine.gain -= by;
    if (mine.gain <= 0) stopMusic();
    else tuneVolume(mine);
  }, FADE_STEP_MS);
}

/** Whether there is any music to mute. */
export const useHasMusic = (): boolean =>
  useSyncExternalStore(
    (tell) => {
      listeners.add(tell);
      return () => listeners.delete(tell);
    },
    () => music !== null,
  );

export const isSoundMuted = (): boolean => isMuted;

export function setMuted(shouldMute: boolean): void {
  isMuted = shouldMute;
  if (music) tuneVolume(music);
}

interface Note {
  semitones: number;
  volume: number;
}

interface Bell {
  player: AudioPlayer;
  isBeingStruck: boolean;
  /** The newest note asked for meanwhile; the ones before it are not worth hearing late. */
  next: Note | null;
}

const bells = new Map<Touch, Bell>();

/**
 * Its session stays open: opening one holds up everything else in the app while the system
 * answers, and by itself the player would close and open it around every touch.
 */
function bellOf(name: Touch): Bell {
  const kept = bells.get(name);
  if (kept) return kept;
  const player = createAudioPlayer(TOUCHES[name], {
    keepAudioSessionActive: true,
  });
  player.shouldCorrectPitch = false;
  const bell: Bell = { player, isBeingStruck: false, next: null };
  bells.set(name, bell);
  return bell;
}

async function strike(bell: Bell, note: Note): Promise<void> {
  const { player } = bell;
  bell.isBeingStruck = true;
  try {
    player.volume = note.volume;
    player.setPlaybackRate(2 ** ((note.semitones + TUNE) / 12));
    await player.seekTo(0);
    // One that still sounds goes on from its start by itself.
    if (!player.playing) player.play();
  } catch (error) {
    console.warn("[first-launch] a sound did not play:", error);
  }
  bell.isBeingStruck = false;
  const { next } = bell;
  bell.next = null;
  if (next) void strike(bell, next);
}

/** One small sound, so many semitones up from its first note. */
export function playTouch(name: Touch, semitones: number, volume: number) {
  if (isMuted) return;
  quietly(() => {
    const bell = bellOf(name);
    const note = { semitones, volume };
    if (bell.isBeingStruck) bell.next = note;
    else void strike(bell, note);
  });
}

/** Read the small sounds before they are needed, so the first touch does not wait for its own. */
export function prepareTouches(): void {
  quietly(() => {
    for (const name of Object.keys(TOUCHES) as Touch[]) bellOf(name);
  });
}

/** For a visit without music: the small sounds alone, by the same manners. */
export function prepareSilence(): void {
  joinTheRoom()
    .then(prepareTouches)
    .catch((error: unknown) =>
      console.warn("[first-launch] sound is not available:", error),
    );
}
