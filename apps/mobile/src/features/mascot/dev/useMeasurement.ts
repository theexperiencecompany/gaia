import { useEffect, useRef, useState } from "react";
import type { Vitals } from "./useVitals";

/** What the screen shows while one line of the table is measured. */
export interface Scene {
  name: string;
  alive: number;
  stills: number;
  /** Whether its look changes all the time. */
  isChanging: boolean;
}

const SCENES: readonly Scene[] = [
  { name: "No GAIA", alive: 0, stills: 0, isChanging: false },
  { name: "1 alive", alive: 1, stills: 0, isChanging: false },
  { name: "3 alive", alive: 3, stills: 0, isChanging: false },
  { name: "6 alive", alive: 6, stills: 0, isChanging: false },
  { name: "1, new looks", alive: 1, stills: 0, isChanging: true },
  { name: "1 + 40 stills", alive: 1, stills: 40, isChanging: false },
  { name: "No GAIA after", alive: 0, stills: 0, isChanging: false },
];
/** The first seconds of a scene are its start, not how it runs. */
const SETTLE_SECONDS = 2;
const SECONDS = 6;

export interface Reading {
  name: string;
  /** The slowest second, and the longest wait between two frames. */
  screenFps: number;
  longestMs: number;
  jsFps: number;
  memoryMb: number;
}

function summary(name: string, seen: readonly Vitals[]): Reading {
  return {
    name,
    screenFps: Math.min(...seen.map(({ screenFps }) => screenFps)),
    longestMs: Math.max(...seen.map(({ longestMs }) => longestMs)),
    jsFps: Math.min(...seen.map(({ jsFps }) => jsFps)),
    memoryMb: Math.max(...seen.map(({ memoryMb }) => memoryMb)),
  };
}

/** Runs every scene in turn and keeps a line of numbers for each. */
export function useMeasurement(vitals: Vitals) {
  const [step, setStep] = useState<number | null>(null);
  const [readings, setReadings] = useState<readonly Reading[]>([]);
  const seen = useRef<Vitals[]>([]);
  const scene = step === null ? null : (SCENES[step] ?? null);

  // One turn each time the vitals change, which is once a second.
  useEffect(() => {
    if (!scene) return;
    seen.current.push(vitals);
    if (seen.current.length < SECONDS) return;
    const reading = summary(scene.name, seen.current.slice(SETTLE_SECONDS));
    seen.current = [];
    setReadings((before) => [...before, reading]);
    setStep((at) => (at === null || at + 1 >= SCENES.length ? null : at + 1));
  }, [vitals, scene]);

  return {
    scene,
    readings,
    start: () => {
      seen.current = [];
      setReadings([]);
      setStep(0);
    },
  };
}
