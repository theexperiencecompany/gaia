/** How a thing travels: stiffness and damping. No bounce once damping is 2 * sqrt(stiffness). */
export interface Feel {
  k: number;
  c: number;
}

export const FEEL = {
  soft: { k: 60, c: 15.5 },
  travel: { k: 120, c: 20 },
  snap: { k: 320, c: 30 },
} satisfies Record<string, Feel>;

interface Spring {
  now: number;
  goal: number;
  speed: number;
  feel: Feel;
}

/** Small enough for the stiffest spring here to stay stable. */
const LONGEST_STEP_S = 0.004;

/** Numbers that chase their goals, keeping their speed when a goal changes. */
export class Springs<K extends string> {
  private readonly springs: Map<K, Spring>;

  constructor(start: Record<K, number>, feel: Feel = FEEL.travel) {
    const entries = Object.entries(start) as [K, number][];
    this.springs = new Map(
      entries.map(([key, at]) => [key, { now: at, goal: at, speed: 0, feel }]),
    );
  }

  private spring(key: K): Spring {
    const spring = this.springs.get(key);
    if (!spring) throw new Error(`No spring called ${key}`);
    return spring;
  }

  get(key: K): number {
    return this.spring(key).now;
  }

  goal(key: K): number {
    return this.spring(key).goal;
  }

  to(goals: Partial<Record<K, number>>, feel?: Feel): void {
    for (const [key, goal] of Object.entries(goals) as [K, number][]) {
      const spring = this.spring(key);
      spring.goal = goal;
      if (feel) spring.feel = feel;
    }
  }

  /** Put something somewhere at once, standing still. */
  set(at: Partial<Record<K, number>>): void {
    for (const [key, value] of Object.entries(at) as [K, number][])
      Object.assign(this.spring(key), { now: value, goal: value, speed: 0 });
  }

  kick(key: K, speed: number): void {
    this.spring(key).speed += speed;
  }

  step(seconds: number): void {
    const steps = Math.max(1, Math.ceil(seconds / LONGEST_STEP_S));
    const h = seconds / steps;
    for (const spring of this.springs.values()) {
      const { k, c } = spring.feel;
      for (let i = 0; i < steps; i++) {
        spring.speed += (k * (spring.goal - spring.now) - c * spring.speed) * h;
        spring.now += spring.speed * h;
      }
    }
  }

  isStill(key: K, by = 0.5): boolean {
    const { goal, now, speed } = this.spring(key);
    return Math.abs(speed) < by && Math.abs(goal - now) < by;
  }
}
