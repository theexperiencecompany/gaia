import type { ChatPlatform } from "@/features/landing/components/phone/messages";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";

export const APP_NAMES: Record<ChatPlatform, string> = {
  imessage: "iMessage",
  whatsapp: "WhatsApp",
  telegram: "Telegram",
  slack: "Slack",
  discord: "Discord",
};

const macos = (name: string) => `/images/icons/macos/${name}.webp`;
const google = (name: string) => `/images/icons/google${name}.webp`;
const GAIA = "/images/landing/gaia-qr.webp";

/** One thing GAIA did, and the app it did it in. */
export interface Did {
  icon: string;
  what: string;
}

/** One job, told twice at once: as a few texts, and as everything GAIA did for them. */
export interface Story {
  id: string;
  app: ChatPlatform;
  /** What GAIA gets done before it asks you. */
  before: readonly Did[];
  /** What it gets done after your yes. */
  afterYes: readonly Did[];
  /** What you text; null when GAIA texts first. */
  ask: string | null;
  offer: string;
  yes: string;
  after: string;
  /** What it does before it asks you. */
  steps: readonly MascotActivity[];
  /** What it does after your yes. */
  finishing: MascotActivity;
}

/** Five jobs, one in each chat app. */
export const STORIES: readonly Story[] = [
  {
    id: "flight",
    app: "imessage",
    before: [
      { icon: macos("mail"), what: "Saw the cancellation email" },
      { icon: GAIA, what: "Compared six other flights" },
    ],
    afterYes: [
      { icon: GAIA, what: "Booked the 14:10" },
      { icon: macos("mail"), what: "Told the hotel you're late" },
      { icon: macos("calendar"), what: "Moved Priya's call to Friday" },
    ],
    ask: null,
    offer:
      "your flight to lisbon got cancelled. take tomorrow's 14:10? i'd tell the hotel and move priya's call too",
    yes: "yes please",
    after: "done. the hotel knows, and priya's call is on friday now",
    steps: [{ state: "browsing" }],
    finishing: { state: "browsing" },
  },
  {
    id: "invoice",
    app: "whatsapp",
    before: [
      { icon: macos("mail"), what: "Found the unpaid invoice" },
      { icon: macos("mail"), what: "Read what they promised" },
      { icon: macos("mail"), what: "Wrote the reminder" },
    ],
    afterYes: [
      { icon: macos("mail"), what: "Sent it" },
      { icon: macos("calendar"), what: "Set a check for Thursday" },
    ],
    ask: "harbor still hasn't paid me",
    offer: "$2,400, three weeks late. i wrote them a friendly nudge. send it?",
    yes: "send it",
    after: "sent. if they go quiet, i'll ask again on thursday",
    steps: [{ state: "searching" }, { state: "writing" }],
    finishing: { state: "sending" },
  },
  {
    id: "slides",
    app: "telegram",
    before: [
      { icon: macos("notion"), what: "Read your notes" },
      { icon: google("sheets"), what: "Pulled this quarter's numbers" },
      { icon: GAIA, what: "Made 12 slides" },
    ],
    afterYes: [
      { icon: GAIA, what: "Added your hiring plan" },
      { icon: macos("drive"), what: "Saved it in your Drive" },
    ],
    ask: "i need slides for monday's board meeting",
    offer:
      "made 12 from your notes. slide 7 needs your hiring plan. how many people?",
    yes: "three",
    after: "added. the deck's in your drive",
    steps: [{ state: "reading" }, { state: "creating" }],
    finishing: { state: "creating" },
  },
  {
    id: "customers",
    app: "slack",
    before: [
      { icon: macos("slack"), what: "Counted 36 complaints" },
      { icon: macos("github"), what: "Saw the fix go live" },
      { icon: macos("mail"), what: "Wrote 36 replies" },
    ],
    afterYes: [
      { icon: macos("mail"), what: "Sent all 36" },
      { icon: GAIA, what: "Watching for anyone still stuck" },
    ],
    ask: null,
    offer:
      "36 customers can't download their reports. the fix went live at 9:20. tell them?",
    yes: "yes",
    after: "all 36 know. i'll watch for anyone it still fails for",
    steps: [{ state: "writing" }],
    finishing: { state: "sending" },
  },
  {
    id: "birthday",
    app: "discord",
    before: [
      { icon: GAIA, what: "Remembered she likes pottery" },
      { icon: "/images/icons/google_maps.webp", what: "Found a class nearby" },
      { icon: macos("calendar"), what: "Checked you're both free" },
    ],
    afterYes: [
      { icon: GAIA, what: "Held two places" },
      { icon: macos("calendar"), what: "Put it in your calendar" },
    ],
    ask: "it's maya's birthday on saturday, help",
    offer:
      "she mentioned pottery in march. there's a class for two on saturday at 3. book it?",
    yes: "perfect, yes",
    after: "held for you both. it just needs your card",
    steps: [{ state: "remembering" }, { state: "places" }],
    finishing: { state: "places" },
  },
];
