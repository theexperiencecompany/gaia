/** The parts of a life Explore is laid out by; a template's categories decide which it sits in. */
export interface Area {
  id: string;
  title: string;
  description: string;
  categories: string[];
  /** The apps that part of life runs on, in the order its tile shows them. */
  apps: string[];
}

export const AREAS: Area[] = [
  {
    id: "work",
    title: "Work",
    description: "Email, meetings, writing and shipping.",
    categories: ["Email", "Meetings", "Content", "Dev", "Focus & planning"],
    apps: [
      "gmail",
      "slack",
      "googlecalendar",
      "notion",
      "linear",
      "github",
      "zoom",
      "jira",
    ],
  },
  {
    id: "personal",
    title: "Personal",
    description: "Home, money, health and the small things.",
    categories: ["Home admin", "Health & habits"],
    apps: [
      "googlecalendar",
      "todoist",
      "google_maps",
      "yelp",
      "instagram",
      "googletasks",
      "dropbox",
      "reddit",
    ],
  },
  {
    id: "school",
    title: "School",
    description: "Classes, notes, deadlines and exams.",
    categories: ["Study"],
    apps: [
      "notion",
      "googledocs",
      "googledrive",
      "googlecalendar",
      "googlesheets",
      "perplexity",
      "todoist",
      "googletasks",
    ],
  },
];

/** The area a recipe's categories put it in, or undefined for a community one nobody filed. */
export function areaOf(categories: string[]): Area | undefined {
  return AREAS.find((area) =>
    area.categories.some((category) => categories.includes(category)),
  );
}
