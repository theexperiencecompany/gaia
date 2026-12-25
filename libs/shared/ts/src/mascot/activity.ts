/** Everything GAIA can act out, by the animated file's own names. */
export const MASCOT_STATES = [
  "idle",
  "listening",
  "thinking",
  "searching",
  "reading",
  "writing",
  "coding",
  "email",
  "sending",
  "scheduling",
  "reminding",
  "remembering",
  "checklist",
  "browsing",
  "creating",
  "delegating",
  "automating",
  "connecting",
  "files",
  "weather",
  "places",
  "nothing",
  "paying",
  "needsYou",
  "done",
  "stuck",
  "asleep",
  "love",
  "morningBrief",
  "posting",
  "chatting",
  "meeting",
  "shopping",
  "analysing",
  "diagramming",
  "screenshot",
  "learning",
  "downloading",
  "support",
  "waiting",
  "pairing",
  "lowOnCredits",
  "celebrating",
] as const;

export type MascotState = (typeof MASCOT_STATES)[number];
export type MascotSky =
  | "sunny"
  | "cloudy"
  | "windy"
  | "rain"
  | "storm"
  | "snow";

/** What GAIA acts out, with the real information it does it with. */
export interface MascotActivity {
  state: MascotState;
  sky?: MascotSky;
  /** The date a calendar lands on. */
  date?: { day: number; month: string };
  /** The logo of the app it is working in, which it holds up. */
  app?: string;
  /** A picture that falls in from above. */
  dropped?: string;
  /** Something it holds in front of it to read: `size` across on a ball of 400, turned over `turns` times. */
  paper?: { src: string; size: number; mood: string; turns?: number };
  /** A few words on a sign. */
  sign?: string;
  /** A mood it keeps, by the animated file's own name. */
  mood?: string;
  /** A picture in lit pixels instead of its eyes: rows split by "/", "#" lit and "." dark. */
  pixels?: string;
}

/** Where GAIA looks: each from -1 to 1 away from the middle; down is positive. */
export interface Gaze {
  x: number;
  y: number;
}

/** What GAIA is doing on screen, and where it looks. */
export interface Act {
  activity: MascotActivity;
  gaze: Gaze;
}
