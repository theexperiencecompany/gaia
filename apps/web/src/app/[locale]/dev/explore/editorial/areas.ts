import type { Template } from "../templateModel";

/** The parts of a life Explore is laid out by; a template's categories decide which it sits in. */
export interface Area {
  id: string;
  title: string;
  description: string;
  categories: string[];
}

export const AREAS: Area[] = [
  {
    id: "work",
    title: "Work",
    description: "Email, meetings, writing and shipping.",
    categories: ["Email", "Meetings", "Content", "Dev", "Focus & planning"],
  },
  {
    id: "personal",
    title: "Personal",
    description: "Home, money, health and the small things.",
    categories: ["Home admin", "Health & habits"],
  },
  {
    id: "school",
    title: "School",
    description: "Classes, notes, deadlines and exams.",
    categories: ["Study"],
  },
];

/** The area a template belongs to, or undefined for a community one nobody filed. */
export function areaOf(template: Template): Area | undefined {
  const { categories } = template.data;
  return AREAS.find((area) =>
    area.categories.some((category) => categories.includes(category)),
  );
}
