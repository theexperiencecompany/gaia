/** How a thing travels: its pull and its drag. A drag near 2 * sqrt(pull) means no bounce. */
export interface Feel {
  k: number;
  c: number;
}

export const FEEL = {
  soft: { k: 60, c: 15.5 },
  travel: { k: 120, c: 20 },
  snap: { k: 320, c: 30 },
} satisfies Record<string, Feel>;

/** A number that chases its goal, keeping its speed when the goal changes. */
export interface Spring {
  now: number;
  goal: number;
  speed: number;
  feel: Feel;
}

const FINEST_STEP_S = 0.004;

export function spring(at: number, feel: Feel = FEEL.travel): Spring {
  "worklet";
  return { now: at, goal: at, speed: 0, feel };
}

export function aim(it: Spring, goal: number, feel?: Feel): void {
  "worklet";
  it.goal = goal;
  if (feel) it.feel = feel;
}

/** Put it somewhere, at rest. */
export function put(it: Spring, at: number): void {
  "worklet";
  it.now = at;
  it.goal = at;
  it.speed = 0;
}

export function step(it: Spring, seconds: number): void {
  "worklet";
  const steps = Math.max(1, Math.ceil(seconds / FINEST_STEP_S));
  const slice = seconds / steps;
  for (let i = 0; i < steps; i++) {
    it.speed += (it.feel.k * (it.goal - it.now) - it.feel.c * it.speed) * slice;
    it.now += it.speed * slice;
  }
}
