import doneUrl from "./assets/done.m4a?url";
import dreamUrl from "./assets/dream.m4a?url";
import nextUrl from "./assets/next.m4a?url";
import tapUrl from "./assets/tap.m4a?url";

const FILES = { dream: dreamUrl, next: nextUrl, done: doneUrl, tap: tapUrl };
type Name = keyof typeof FILES;

/** The small sounds are recorded in D and the music is in F. */
const TUNE_SEMITONES = 3;
/** The music's volume, and what it drops to under somebody typing. */
const FULL = 0.7;
const BACK = 0.3;

/** The music and the small sounds. The music plays once and ends by itself. */
export class Sound {
  isOn = true;
  private readonly context = new AudioContext();
  private readonly out = this.context.createGain();
  private readonly buffers = new Map<Name, AudioBuffer>();
  private music: { source: AudioBufferSourceNode; gain: GainNode } | null =
    null;

  constructor() {
    this.out.connect(this.context.destination);
    document.addEventListener("visibilitychange", () => {
      const change = document.hidden
        ? this.context.suspend()
        : this.context.resume();
      change.catch(console.error);
    });
  }

  /** Have everything here first, so the picture and the music start together. */
  async load(): Promise<void> {
    const names = Object.keys(FILES) as Name[];
    await Promise.all(
      names.map(async (name) => {
        const file = await fetch(FILES[name]);
        if (!file.ok) throw new Error(`${name} did not load: ${file.status}`);
        const bytes = await file.arrayBuffer();
        this.buffers.set(name, await this.context.decodeAudioData(bytes));
      }),
    );
  }

  private play(name: Name, volume: number, rate: number, from = 0) {
    const source = this.context.createBufferSource();
    const gain = this.context.createGain();
    source.buffer = this.buffers.get(name) ?? null;
    source.playbackRate.value = rate;
    gain.gain.value = volume;
    source.connect(gain).connect(this.out);
    source.start(0, from);
    return { source, gain };
  }

  startMusic(from: number): void {
    this.stopMusic(0.6);
    this.music = this.play("dream", FULL, 1, from);
  }

  stopMusic(seconds: number): void {
    if (!this.music) return;
    const { source, gain } = this.music;
    gain.gain.setTargetAtTime(0, this.context.currentTime, seconds / 3);
    source.stop(this.context.currentTime + seconds * 1.6);
    this.music = null;
  }

  /** Step back while they type, or come forward again. */
  stepBack(isBack: boolean): void {
    this.music?.gain.gain.setTargetAtTime(
      isBack ? BACK : FULL,
      this.context.currentTime,
      0.5,
    );
  }

  touch(name: Exclude<Name, "dream">, volume: number, semitones = 0): void {
    this.play(name, volume, 2 ** ((semitones + TUNE_SEMITONES) / 12));
  }

  toggle(): void {
    this.isOn = !this.isOn;
    this.out.gain.setTargetAtTime(
      this.isOn ? 1 : 0,
      this.context.currentTime,
      0.08,
    );
  }
}
