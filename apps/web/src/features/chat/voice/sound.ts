import { heardVoice } from "@/features/mascot/lib/voice";
import { currentCall } from "@/stores/voiceModeStore";

type Tones = [low: number, middle: number, high: number];

/** What is heard in the call right now, for everything that moves with it; written every frame, so it is no state. */
export const callSound = {
  you: 0,
  gaia: 0,
  /** How much of it is low, middle and high, each 0 to 1. */
  tones: [0, 0, 0] as Tones,
};

/** How fast it follows a sound that grows, and one that fades, per second. */
const ATTACK = 30;
const RELEASE = 10;
const GAIN = 7;
const WINDOW = 512;
/** Where each tone lies, in hertz, and how much quieter speech is there. */
const BANDS = [
  [80, 350, 1.2],
  [350, 1600, 1.7],
  [1600, 6000, 2.6],
] as const;
const SILENCE: Tones = [0, 0, 0];

const eased = (from: number, to: number, seconds: number) =>
  from +
  (to - from) * (1 - Math.exp(-seconds * (to > from ? ATTACK : RELEASE)));

interface Ear {
  level: () => number;
  tones: () => Tones;
}

function listenTo(context: AudioContext, track: MediaStreamTrack): Ear {
  const analyser = context.createAnalyser();
  analyser.fftSize = WINDOW;
  context.createMediaStreamSource(new MediaStream([track])).connect(analyser);
  const wave = new Float32Array(analyser.fftSize);
  const parts = new Uint8Array(analyser.frequencyBinCount);
  const bin = context.sampleRate / analyser.fftSize;
  const between = ([from, to, gain]: (typeof BANDS)[number]) => {
    const some = parts.subarray(Math.floor(from / bin), Math.ceil(to / bin));
    const sum = some.reduce((all, value) => all + value, 0);
    return Math.min(1, (sum / some.length / 255) * gain);
  };
  return {
    level: () => {
      analyser.getFloatTimeDomainData(wave);
      const power = wave.reduce((sum, value) => sum + value * value, 0);
      return Math.min(1, Math.sqrt(power / wave.length) * GAIN);
    },
    tones: () => {
      analyser.getByteFrequencyData(parts);
      return [between(BANDS[0]), between(BANDS[1]), between(BANDS[2])];
    },
  };
}

/** Keep the sound up to date from both ends of the call, until told to stop. */
export function followSound(
  yours: MediaStreamTrack | null,
  gaias: MediaStreamTrack | null,
): () => void {
  const context = new AudioContext();
  const you = yours && listenTo(context, yours);
  const gaia = gaias && listenTo(context, gaias);
  let before = performance.now();
  let frame = 0;
  const tick = (now: number) => {
    frame = requestAnimationFrame(tick);
    const seconds = Math.min(0.05, (now - before) / 1000);
    before = now;
    const { phase, isMuted } = currentCall();
    // While GAIA talks, the microphone hears GAIA too.
    const yourEar = phase === "gaia" || isMuted ? null : you;
    callSound.you = eased(callSound.you, yourEar?.level() ?? 0, seconds);
    callSound.gaia = eased(callSound.gaia, gaia?.level() ?? 0, seconds);
    const tones = (phase === "gaia" ? gaia : yourEar)?.tones() ?? SILENCE;
    for (const [at, tone] of tones.entries())
      callSound.tones[at] = eased(callSound.tones[at], tone, seconds);
    heardVoice.level = callSound.you;
  };
  frame = requestAnimationFrame(tick);
  return () => {
    cancelAnimationFrame(frame);
    Object.assign(callSound, { you: 0, gaia: 0, tones: [0, 0, 0] });
    heardVoice.level = 0;
    void context.close();
  };
}
