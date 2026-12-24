import { Gaia } from "./gaia";
import { Sound } from "./sound";

/** An element of index.html, by its id. */
export function element<T extends HTMLElement = HTMLElement>(id: string): T {
  const found = document.getElementById(id);
  if (!found) throw new Error(`No #${id} on the page`);
  return found as T;
}

export const gaia = new Gaia(element<HTMLCanvasElement>("gaia"));
export const sound = new Sound();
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
