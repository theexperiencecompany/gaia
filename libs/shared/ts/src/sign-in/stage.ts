import { Gaia } from "./gaia";
import type { MascotFiles } from "./mascot.types";

/** The small sounds. The desktop app has them; a page in a browser stays quiet. */
export interface Sounds {
  touch: (
    name: "next" | "done" | "tap",
    volume: number,
    semitones?: number,
  ) => void;
}

/** Everything the sign-in draws on, inside one element of a page. */
export interface Stage {
  root: HTMLElement;
  room: HTMLCanvasElement;
  pen: HTMLCanvasElement;
  words: HTMLElement;
  gaia: Gaia;
  sounds: Sounds;
  /** Aborted when the page is left: listeners, timers and drawing end with it. */
  signal: AbortSignal;
}

function add<K extends keyof HTMLElementTagNameMap>(
  parent: HTMLElement,
  tag: K,
  className: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  parent.append(node);
  return node;
}

export function setStage(
  root: HTMLElement,
  files: MascotFiles,
  sounds: Sounds,
  signal: AbortSignal,
): Stage {
  const ink = add(root, "div", "ink");
  ink.setAttribute("aria-hidden", "true");
  const room = add(ink, "canvas", "room");
  const pen = add(ink, "canvas", "pen");
  const gaia = new Gaia(add(ink, "canvas", "gaia"), files, signal);
  // A page sent with its first words already has the place for them.
  const words =
    root.querySelector<HTMLElement>(".words") ?? add(root, "div", "words");
  // Behind the words, whichever came first.
  words.before(ink);
  signal.addEventListener("abort", () => ink.remove());
  return { root, room, pen, words, gaia, sounds, signal };
}

export const EASE = "cubic-bezier(.2,0,0,1)";

export interface Point {
  x: number;
  y: number;
}

export const clamp = (value: number) => Math.min(1, Math.max(0, value));
export const smooth = (value: number) => {
  const t = clamp(value);
  return t * t * (3 - 2 * t);
};

/** One clock for the whole opening, so skipping ahead moves everything at once. */
export class Clock {
  private ahead = 0;
  private readonly began = performance.now();

  ms(): number {
    return performance.now() - this.began + this.ahead;
  }

  async until(ms: number): Promise<void> {
    while (this.ms() < ms)
      await new Promise((resolve) =>
        setTimeout(resolve, Math.min(24, Math.max(1, ms - this.ms()))),
      );
  }

  wait(ms: number): Promise<void> {
    return this.until(this.ms() + ms);
  }

  skipTo(ms: number): void {
    this.ahead += Math.max(0, ms - this.ms());
  }
}
