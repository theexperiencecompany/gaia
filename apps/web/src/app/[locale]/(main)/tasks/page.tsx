import type { Metadata } from "next";

import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Tasks",
  description:
    "Your to-dos and reminders, and everything GAIA does for you, on one page.",
  path: "/tasks",
});

/** TasksLayout renders the page; this route carries its metadata. */
export default function Page() {
  return null;
}
