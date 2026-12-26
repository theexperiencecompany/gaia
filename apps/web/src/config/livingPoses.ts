import { DEFAULT_MASCOT, type MascotLook } from "@shared/mascot/options";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import type { GaiaPose } from "@/config/gaiaPoses";

interface LivingPose {
  /** Where the ball is in the pose's picture, as shares of the picture's height. */
  ball: { left: number; top: number; size: number };
  look: MascotLook;
  activity: HandsFullActivity;
  /** The mood a click puts it in for a moment. */
  reaction: string;
}

/** What each pose at the top of a page does once it is alive: the act its picture was taken of. */
export const LIVING_POSES = {
  browser: {
    ball: { left: 0.0004, top: 0, size: 0.9242 },
    look: DEFAULT_MASCOT,
    activity: { state: "browsing" },
    reaction: "amazed",
  },
  brush: {
    ball: { left: 0.171, top: 0.0002, size: 0.9673 },
    look: DEFAULT_MASCOT,
    activity: { state: "creating" },
    reaction: "proud",
  },
  calendar: {
    ball: { left: 0.0003, top: 0.0002, size: 0.9194 },
    look: DEFAULT_MASCOT,
    activity: { state: "scheduling" },
    reaction: "ticks",
  },
  card: {
    ball: { left: 0.0004, top: 0.0001, size: 0.9067 },
    look: DEFAULT_MASCOT,
    activity: { state: "paying" },
    reaction: "stars",
  },
  chats: {
    ball: { left: 0.0004, top: 0, size: 0.8967 },
    look: DEFAULT_MASCOT,
    activity: { state: "chatting" },
    reaction: "beam",
  },
  coder: {
    ball: { left: 0.0004, top: 0.0004, size: 0.9082 },
    look: DEFAULT_MASCOT,
    activity: { state: "coding" },
    reaction: "excited",
  },
  coffee: {
    ball: { left: 0.0004, top: 0, size: 0.9116 },
    look: DEFAULT_MASCOT,
    activity: { state: "morningBrief" },
    reaction: "content",
  },
  dev: {
    ball: { left: 0.077, top: 0.1076, size: 0.8087 },
    look: { ...DEFAULT_MASCOT, earwear: "studio-headphones" },
    activity: { state: "coding" },
    reaction: "excited",
  },
  stuck: {
    ball: { left: 0.0002, top: 0.0003, size: 0.9971 },
    look: DEFAULT_MASCOT,
    activity: { state: "idle", mood: "spirals" },
    reaction: "relieved",
  },
  laptop: {
    ball: { left: 0.0004, top: 0, size: 0.9067 },
    look: DEFAULT_MASCOT,
    activity: { state: "coding" },
    reaction: "excited",
  },
  party: {
    ball: { left: 0.0002, top: 0.2888, size: 0.7091 },
    look: { ...DEFAULT_MASCOT, headwear: "party-hat" },
    activity: { state: "idle", mood: "stars" },
    reaction: "delighted",
  },
  door: {
    ball: { left: 0.0001, top: 0.0003, size: 0.9974 },
    look: DEFAULT_MASCOT,
    activity: { state: "idle" },
    reaction: "surprised",
  },
  download: {
    ball: { left: 0.0004, top: 0, size: 0.9116 },
    look: DEFAULT_MASCOT,
    activity: { state: "downloading" },
    reaction: "ticks",
  },
  email: {
    ball: { left: 0.0002, top: 0.0003, size: 0.9096 },
    look: DEFAULT_MASCOT,
    activity: { state: "email" },
    reaction: "hearts",
  },
  folder: {
    ball: { left: 0.0004, top: 0, size: 0.9117 },
    look: DEFAULT_MASCOT,
    activity: { state: "files" },
    reaction: "proud",
  },
  glasses: {
    ball: { left: 0.0006, top: 0.0001, size: 0.8939 },
    look: { ...DEFAULT_MASCOT, eyewear: "wire-rounds" },
    activity: { state: "reading" },
    reaction: "smug",
  },
  laurel: {
    ball: { left: 0.0665, top: 0.0397, size: 0.958 },
    look: { ...DEFAULT_MASCOT, headwear: "laurel" },
    activity: { state: "idle", mood: "happy" },
    reaction: "proud",
  },
  list: {
    ball: { left: 0.0004, top: 0, size: 0.9116 },
    look: DEFAULT_MASCOT,
    activity: { state: "checklist" },
    reaction: "beam",
  },
  love: {
    ball: { left: 0.0008, top: 0.0011, size: 0.9959 },
    look: DEFAULT_MASCOT,
    activity: { state: "love" },
    reaction: "adoring",
  },
  machine: {
    ball: { left: 0.0184, top: 0.0001, size: 0.9107 },
    look: DEFAULT_MASCOT,
    activity: { state: "automating" },
    reaction: "delighted",
  },
  monocle: {
    ball: { left: 0.0005, top: 0.0001, size: 0.894 },
    look: { ...DEFAULT_MASCOT, eyewear: "monocle" },
    activity: { state: "reading" },
    reaction: "skeptical",
  },
  pen: {
    ball: { left: 0.0002, top: 0.0002, size: 0.887 },
    look: DEFAULT_MASCOT,
    activity: { state: "writing" },
    reaction: "determined",
  },
  plug: {
    ball: { left: 0.0921, top: 0, size: 0.8846 },
    look: DEFAULT_MASCOT,
    activity: { state: "connecting" },
    reaction: "shocked",
  },
  reading: {
    ball: { left: 0.0008, top: 0.0007, size: 0.8934 },
    look: DEFAULT_MASCOT,
    activity: { state: "reading" },
    reaction: "amazed",
  },
  research: {
    ball: { left: 0.0002, top: 0.0001, size: 0.9891 },
    look: DEFAULT_MASCOT,
    activity: { state: "searching" },
    reaction: "surprised",
  },
  ring: {
    ball: { left: 0.0005, top: 0, size: 0.9504 },
    look: DEFAULT_MASCOT,
    activity: { state: "support" },
    reaction: "relieved",
  },
  team: {
    ball: { left: 0.1685, top: 0.0003, size: 0.9353 },
    look: DEFAULT_MASCOT,
    activity: { state: "delegating" },
    reaction: "cheeky",
  },
  walk: {
    ball: { left: 0.0007, top: 0.0011, size: 0.996 },
    look: DEFAULT_MASCOT,
    activity: { state: "idle", mood: "happy" },
    reaction: "beam",
  },
  wink: {
    ball: { left: 0.0007, top: 0, size: 0.9987 },
    look: DEFAULT_MASCOT,
    activity: { state: "idle", mood: "wink" },
    reaction: "cheeky",
  },
} as const satisfies Partial<Record<GaiaPose, LivingPose>>;

export type PagePose = keyof typeof LIVING_POSES;
