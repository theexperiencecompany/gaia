const macos = (name: string) => `/images/icons/macos/${name}.webp`;
const icon = (file: string) => `/images/icons/${file}`;

export interface AppSpot {
  name: string;
  /** What GAIA does there, after its name. */
  does: string;
  src: string;
  /** A bare logo, which needs a tile under it; the rest are drawn as app icons. */
  isLogo?: boolean;
  /** Its middle, in percent of the cloud. */
  x: number;
  y: number;
  size: number;
  tilt: number;
  /** Further from GAIA: smaller and fainter, and left out on a phone. */
  isFar?: boolean;
}

/** Apps GAIA really works in, placed by hand around it. */
export const APP_SPOTS: readonly AppSpot[] = [
  {
    name: "Gmail",
    does: "sorts your mail and has the replies ready",
    src: icon("gmail.webp"),
    isLogo: true,
    x: 65,
    y: 26,
    size: 68,
    tilt: -6,
  },
  {
    name: "Google Calendar",
    does: "finds the time and moves what clashes",
    src: icon("googlecalendar.webp"),
    isLogo: true,
    x: 33,
    y: 28,
    size: 66,
    tilt: 7,
  },
  {
    name: "Slack",
    does: "catches you up and posts for you",
    src: macos("slack"),
    x: 69,
    y: 70,
    size: 64,
    tilt: -8,
  },
  {
    name: "Notion",
    does: "writes the page and keeps it current",
    src: macos("notion"),
    x: 32,
    y: 74,
    size: 64,
    tilt: 9,
  },
  {
    name: "Google Drive",
    does: "finds the file, or makes it",
    src: macos("drive"),
    x: 49,
    y: 12,
    size: 58,
    tilt: 5,
  },
  {
    name: "GitHub",
    does: "opens the issue and the pull request",
    src: macos("github"),
    x: 51,
    y: 88,
    size: 60,
    tilt: -6,
  },
  {
    name: "WhatsApp",
    does: "is right there in your chats",
    src: macos("whatsapp"),
    x: 78,
    y: 46,
    size: 60,
    tilt: 6,
  },
  {
    name: "Todoist",
    does: "adds the task, then does it",
    src: macos("todoist"),
    x: 22,
    y: 51,
    size: 58,
    tilt: -7,
  },
  {
    name: "Zoom",
    does: "sets up the call and preps you for it",
    src: macos("zoom"),
    x: 83,
    y: 18,
    size: 46,
    tilt: 10,
    isFar: true,
  },
  {
    name: "Google Docs",
    does: "writes the draft",
    src: icon("googledocs.webp"),
    isLogo: true,
    x: 17,
    y: 16,
    size: 44,
    tilt: -8,
    isFar: true,
  },
  {
    name: "HubSpot",
    does: "updates the deal after every call",
    src: macos("hubspot"),
    x: 86,
    y: 80,
    size: 46,
    tilt: -9,
    isFar: true,
  },
  {
    name: "Google Sheets",
    does: "fills it in and charts it",
    src: icon("googlesheets.webp"),
    isLogo: true,
    x: 14,
    y: 85,
    size: 44,
    tilt: 9,
    isFar: true,
  },
  {
    name: "Trello",
    does: "moves the card when it's done",
    src: macos("trello"),
    x: 7,
    y: 48,
    size: 42,
    tilt: 8,
    isFar: true,
  },
  {
    name: "Instagram",
    does: "writes the post and puts it up",
    src: macos("instagram"),
    x: 94,
    y: 50,
    size: 42,
    tilt: -8,
    isFar: true,
  },
  {
    name: "Asana",
    does: "keeps every task up to date",
    src: macos("asana"),
    x: 4,
    y: 20,
    size: 38,
    tilt: -10,
    isFar: true,
  },
  {
    name: "Airtable",
    does: "keeps the table tidy",
    src: macos("airtable"),
    x: 96,
    y: 22,
    size: 38,
    tilt: 9,
    isFar: true,
  },
  {
    name: "Microsoft Teams",
    does: "catches you up and replies",
    src: macos("teams"),
    x: 3,
    y: 78,
    size: 38,
    tilt: -7,
    isFar: true,
  },
  {
    name: "LinkedIn",
    does: "writes the post you keep putting off",
    src: icon("linkedin.svg"),
    isLogo: true,
    x: 97,
    y: 79,
    size: 36,
    tilt: 8,
    isFar: true,
  },
];
