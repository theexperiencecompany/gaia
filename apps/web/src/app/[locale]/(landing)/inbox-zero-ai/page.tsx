import "../../../styles/content.css";
import type { Metadata } from "next";

import JsonLd from "@/components/seo/JsonLd";
import {
  INBOX_ZERO_FAQS,
  INBOX_ZERO_TRIAGE_STEPS,
} from "@/features/landing/data/landingFaqs";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateHowToSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import InboxZeroAiClient from "./InboxZeroAiClient";

const PAGE_TITLE = "AI Email Triage: Reach Inbox Zero in Gmail Automatically";
const PAGE_DESCRIPTION =
  "GAIA reads your inbox, labels emails by urgency, drafts replies, and creates tasks automatically. Reach inbox zero without spending hours in email.";

export const metadata: Metadata = generatePageMetadata({
  title: PAGE_TITLE,
  description: PAGE_DESCRIPTION,
  path: "/inbox-zero-ai",
  card: { title: "Reach Inbox Zero with AI", pose: "email" },
  markdown: true,
  keywords: [
    "inbox zero AI",
    "AI email triage",
    "automated inbox management",
    "email management AI",
    "AI for inbox zero",
    "AI email assistant",
    "Gmail AI triage",
    "automatic email sorting AI",
    "email automation tool",
    "smart inbox AI",
  ],
});

export default function InboxZeroAiPage() {
  const webPageSchema = generateWebPageSchema(
    PAGE_TITLE,
    PAGE_DESCRIPTION,
    `${siteConfig.url}/inbox-zero-ai`,
    [
      { name: "Home", url: siteConfig.url },
      {
        name: "Inbox Zero with AI",
        url: `${siteConfig.url}/inbox-zero-ai`,
      },
    ],
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    {
      name: "Inbox Zero with AI",
      url: `${siteConfig.url}/inbox-zero-ai`,
    },
  ]);

  const howToSchema = generateHowToSchema(
    "How to Reach Inbox Zero with GAIA AI",
    "Set up GAIA to automatically triage your Gmail inbox in three steps.",
    INBOX_ZERO_TRIAGE_STEPS,
  );

  const faqSchema = generateFAQSchema(INBOX_ZERO_FAQS);

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          faqSchema,
          howToSchema,
          generateProductSchema(),
        ]}
      />
      <InboxZeroAiClient />
    </>
  );
}
