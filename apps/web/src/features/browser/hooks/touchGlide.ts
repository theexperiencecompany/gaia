import {
  LIVE_GLIDE_DECAY_MS,
  LIVE_GLIDE_MIN_SPEED,
  LIVE_GLIDE_SAMPLE_MS,
} from "../constants";

const FRAME_MS = 1000 / 60;

interface Step {
  dx: number;
  dy: number;
}

/**
 * What a finger's scroll does once it lifts: the page keeps its speed and slows to a
 * stop, as a phone's own pages do. `scrollBy` takes each step, in the finger's pixels.
 */
export function touchGlide(scrollBy: (step: Step) => void) {
  // Each move, from when to when.
  let samples: (Step & { from: number; at: number })[] = [];
  let lastAt = 0;
  let raf = 0;

  const speedAtRelease = (now: number): Step => {
    const recent = samples.filter((s) => now - s.at <= LIVE_GLIDE_SAMPLE_MS);
    const sum = recent.reduce(
      (total, s) => ({ dx: total.dx + s.dx, dy: total.dy + s.dy }),
      { dx: 0, dy: 0 },
    );
    // A flick can be shorter than the sample; a frame at least, so one move is no leap.
    const took = Math.max(now - (recent[0]?.from ?? now), FRAME_MS);
    return { dx: sum.dx / took, dy: sum.dy / took };
  };

  return {
    /** The finger moved the page this far. */
    moved: (step: Step) => {
      const at = performance.now();
      samples.push({ ...step, from: lastAt, at });
      lastAt = at;
    },
    /** The finger lifted: glide on from the speed it had. */
    release: () => {
      let last = performance.now();
      let speed = speedAtRelease(last);
      samples = [];
      const glide = () => {
        if (Math.hypot(speed.dx, speed.dy) < LIVE_GLIDE_MIN_SPEED) {
          raf = 0;
          return;
        }
        raf = requestAnimationFrame(() => {
          const now = performance.now();
          const kept = Math.exp((last - now) / LIVE_GLIDE_DECAY_MS);
          const travel = LIVE_GLIDE_DECAY_MS * (1 - kept);
          scrollBy({ dx: speed.dx * travel, dy: speed.dy * travel });
          speed = { dx: speed.dx * kept, dy: speed.dy * kept };
          last = now;
          glide();
        });
      };
      glide();
    },
    /** A finger is down: stop where it is; true when it was still gliding. */
    stop: (): boolean => {
      const gliding = raf !== 0;
      cancelAnimationFrame(raf);
      raf = 0;
      samples = [];
      lastAt = performance.now();
      return gliding;
    },
  };
}
