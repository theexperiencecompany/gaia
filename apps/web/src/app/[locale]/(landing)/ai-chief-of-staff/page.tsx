import "../../../styles/content.css";
import type { Metadata } from "next";
import JsonLd from "@/components/seo/JsonLd";
import { AI_CHIEF_OF_STAFF_FAQS } from "@/features/landing/data/landingFaqs";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import AiChiefOfStaffClient from "./AiChiefOfStaffClient";

export const metadata: Metadata = generatePageMetadata({
  title: "AI Chief of Staff: Your Proactive AI That Runs Your Day",
  description:
    "GAIA is your AI chief of staff: it reads your inbox, prepares briefings, schedules meetings, tracks follow-ups and manages your day proactively, before you ask.",
  path: "/ai-chief-of-staff",
  card: { title: "Your AI chief of staff", pose: "calendar" },
  markdown: true,
  keywords: [
    "AI chief of staff",
    "AI executive assistant",
    "proactive AI assistant",
    "AI that manages your day",
    "AI morning briefing",
    "AI for founders",
    "AI for executives",
    "personal AI chief of staff",
    "AI operations manager",
    "AI inbox management",
  ],
});

export default function AiChiefOfStaffPage() {
  const webPageSchema = generateWebPageSchema(
    "AI Chief of Staff: Your Proactive AI That Runs Your Day | GAIA",
    "GAIA is your AI chief of staff: it reads your inbox, prepares briefings, schedules meetings, tracks follow-ups and manages your day proactively, before you ask.",
    `${siteConfig.url}/ai-chief-of-staff`,
    [
      { name: "Home", url: siteConfig.url },
      {
        name: "AI Chief of Staff",
        url: `${siteConfig.url}/ai-chief-of-staff`,
      },
    ],
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    {
      name: "AI Chief of Staff",
      url: `${siteConfig.url}/ai-chief-of-staff`,
    },
  ]);

  const faqSchema = generateFAQSchema(AI_CHIEF_OF_STAFF_FAQS);

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          faqSchema,
          generateProductSchema(),
        ]}
      />
      <AiChiefOfStaffClient />
    </>
  );
}
