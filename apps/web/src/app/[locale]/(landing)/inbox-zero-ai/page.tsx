import type { Metadata } from "next";

import { EffectMarketingInboxZeroBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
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

const faqs = [
  {
    question: "How do I get to inbox zero with AI?",
    answer:
      "Let the AI do the first pass. Connect Gmail and GAIA labels each email by urgency, drafts replies to the ones that need you, turns requests into tasks and archives what needs nothing, so what is left in your inbox is only what needs your decision.",
  },
  {
    question: "Does GAIA read my emails?",
    answer:
      "Yes, that's how it triages them. GAIA reads the subject, sender, and body of each email to classify urgency and draft replies. On the self-hosted tier, this processing happens entirely on your own server. On the cloud tier, emails are processed securely and never used to improve our services. To generate responses, email content is shared with third-party AI model providers as described in our Privacy Policy.",
  },
  {
    question: "Can I customize how GAIA triages my inbox?",
    answer:
      "Yes. You can define custom rules in natural language, for example, 'anything from my investors is always urgent' or 'newsletters go straight to archive.' GAIA learns your preferences over time and applies them consistently.",
  },
  {
    question: "Will GAIA accidentally delete important emails?",
    answer:
      "GAIA never deletes emails. It labels and archives, which means everything is still there, just organized. The archive operation in Gmail moves emails out of your inbox but keeps them fully accessible. You can always find an archived email via search.",
  },
  {
    question: "Does this work with Google Workspace?",
    answer:
      "Yes. GAIA connects to Gmail via the official Google OAuth integration and works with both personal Gmail accounts and Google Workspace (formerly G Suite) accounts. Enterprise Workspace accounts may require admin approval for the OAuth connection.",
  },
];

const triageSteps = [
  {
    name: "Connect your Gmail account",
    text: "Authorize GAIA to access your Gmail via Google OAuth. This takes under 2 minutes and uses the official Google API, no password sharing, no third-party scraping.",
  },
  {
    name: "Set your triage preferences",
    text: "Tell GAIA in plain English which senders and topics are high priority, which are noise, and what your preferred reply style looks like. GAIA adapts to your preferences immediately.",
  },
  {
    name: "Wake up to an organized inbox",
    text: "GAIA runs your triage overnight (or in real-time during the day). You open your inbox to labeled, prioritized emails and drafted replies waiting for your approval.",
  },
];

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface InboxZeroAiPageProps {
  readonly searchParams: Promise<{ effect?: string }>;
}

/**
 * The `?effect=1` preview keeps the page's JSON-LD and swaps the client for the
 * ported sections; the port owns the same `w-full` wrapper and FinalSection.
 */
export default async function InboxZeroAiPage({
  searchParams,
}: InboxZeroAiPageProps) {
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
    triageSteps,
  );

  const faqSchema = generateFAQSchema(faqs);

  if (EFFECT_UI_ENABLED) {
    const { effect } = await searchParams;
    if (effect === "1") {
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
          <EffectMarketingInboxZeroBranch apiBaseUrl={API_BASE_URL} />
        </>
      );
    }
  }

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
