import type { BestAssistantHubProps } from "@heygaia/effect-ui/pages/marketing/BestAssistantHubPage";
import type { Metadata } from "next";

import { EffectMarketingBestAssistantHubBranch } from "@/components/effect/EffectMarketingBranch";
import BestAssistantHub from "@/components/seo/BestAssistantHub";
import {
  type BestHubConfig,
  generateBestHubMetadata,
} from "@/components/seo/bestAssistantHubConfig";
import { loadBestHubData } from "@/components/seo/bestAssistantHubData";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  CATEGORY_ORDER,
  COMPARISON_CATEGORIES,
} from "@/features/comparisons/data/categories";
import { canonicalHref } from "@/lib/canonicalLinks";
import { CURRENT_YEAR_TOKEN, fillCurrentYear } from "@/lib/feature-data";
import { MARKETING_PAGES } from "@/lib/marketingPages";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateItemListSchema,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

// GAIA excluded (it is row #1, "our pick"). Every slug must exist in
// public/data/comparisons/{slug}.json. Missing slugs throw at render.
// Hoisted so the "Top N" copy below always equals GAIA + ranked runners-up.
const RANKED_SLUGS = [
  "superhuman",
  "sanebox",
  "shortwave",
  "missive",
  "spark",
] as const;

const CONFIG: BestHubConfig = {
  pagePath: "/best-ai-email-assistant",
  pageTitle: `Best AI Email Assistant: ${RANKED_SLUGS.length + 1} Top Picks for ${CURRENT_YEAR_TOKEN}`,
  pageDescription: `We ranked ${RANKED_SLUGS.length} AI email assistants by how much inbox work they take off your plate. GAIA is our pick for triage, drafts, and follow-ups.`,
  keywords: [
    "best AI email assistant",
    "AI email assistant",
    "best email AI",
    "Superhuman alternative",
    "SaneBox alternative",
    "Shortwave alternative",
    "AI inbox assistant",
    `best AI email assistant ${CURRENT_YEAR_TOKEN}`,
  ],
  breadcrumbName: "Best AI Email Assistant",
  heading: `Best AI Email Assistant: Our Top ${RANKED_SLUGS.length + 1} for ${CURRENT_YEAR_TOKEN}`,
  subheading:
    "Ranked by how much inbox work each assistant takes off your plate, not by hype. GAIA is our pick. The rest are described fairly, with links to our full comparisons so you can check our work.",
  intro: (
    <>
      <p>
        Every email tool promises inbox zero. Most of them deliver a faster way
        to do the same work yourself: keyboard shortcuts, smart folders, AI
        compose. The inbox still fills, and you still empty it.
      </p>
      <p>
        That is the test behind this ranking. We looked at the AI email
        assistants people actually use, from Superhuman and SaneBox to
        Shortwave, Missive, and Spark, and asked one question: how much of your
        inbox does it handle without you? Tools that only speed you up rank
        below tools that take the work away.
      </p>
      <p>
        GAIA is our pick, and yes, we make it. It sits at number one for one
        reason: it is the only assistant on this list that triages urgency,
        drafts replies, creates tasks from threads, and chases follow-ups on its
        own. Every competitor below is described in its own words from our
        published comparisons, each linked so you can verify every claim.
      </p>
    </>
  ),
  tableAriaLabel: `Top ${RANKED_SLUGS.length + 1} AI email assistants ranked`,
  tableTitle: `The top ${RANKED_SLUGS.length + 1} at a glance`,
  gaiaBestFor: "Proactive inbox work",
  gaiaTake:
    "Triages urgency, drafts replies, and creates tasks across your tools before you ask.",
  pickBody:
    "GAIA is a proactive productivity OS that manages your inbox autonomously. It triages messages by urgency, drafts context-aware replies, converts threads into tasks and calendar events, and chains those actions into cross-tool workflows spanning Gmail, Slack, Notion, and the rest of your tools. Its code is source-available under the PolyForm Noncommercial license, so you can inspect exactly how your data is handled.",
  pickCompareHref: "/compare/superhuman",
  pickCompareLabel: "See GAIA vs Superhuman head-to-head",
  pickAlternativeHref: "/compare/superhuman",
  pickAlternativeLabel: "Best Superhuman alternative guide",
  rankedSlugs: RANKED_SLUGS,
  bestFor: {
    superhuman: "Blazing through Gmail and Outlook by keyboard",
    sanebox: "Filtering any inbox into smart folders",
    shortwave: "AI writing and summaries inside Gmail",
    missive: "Teams sharing one inbox",
    spark: "A smarter cross-platform inbox",
  },
  shortVersion: {
    superhuman: "The fastest email client in the world. You do email faster.",
    sanebox: "A proven filter that moves non-urgent mail aside. Never acts.",
    shortwave: "Best-in-class AI writing help and summaries, Gmail only.",
    missive:
      "Shared inboxes and in-thread chat. Collaboration, not automation.",
    spark: "AI compose and Smart Inbox everywhere. A client, not an agent.",
  },
  faqs: [
    {
      question: "What is the best AI email assistant right now?",
      answer:
        "There is no single best for everyone. Email clients such as Superhuman, Shortwave, and Spark make you faster at doing email yourself, while SaneBox quietly filters noise aside. GAIA is our pick because it removes the work instead of speeding it up: it triages urgency, drafts replies, creates tasks from threads, and schedules follow-ups before you ask.",
    },
    {
      question: "Superhuman vs GAIA: should I pick speed or delegation?",
      answer:
        "Pick Superhuman if you enjoy living in your inbox and want to process it faster through keyboard discipline and a premium client. Pick GAIA if you would rather process less of it: GAIA reads, triages, replies, and converts email into tasks and calendar events autonomously, then connects those actions to the rest of your tools. One makes you faster, the other makes email smaller.",
    },
    {
      question:
        "Is there an AI email assistant that handles my inbox automatically?",
      answer:
        "Yes. GAIA watches your Gmail inbox on its own: it labels what is urgent, drafts replies for you to review, turns action items into tasks and reminds you about threads waiting on a reply. Most email clients on this list speed up your own triage; GAIA does the first pass for you.",
    },
    {
      question: "Which AI drafts email replies for me in Gmail?",
      answer:
        "Gemini in Gmail drafts a reply when you ask with Help me write, and Superhuman and Shortwave draft replies inside their own apps. GAIA drafts replies in your Gmail using the thread, your calendar and what it remembers about you, and can draft them as new email arrives instead of waiting for you to open each one.",
    },
    {
      question: "Can I use GAIA alongside Superhuman, Shortwave, or Spark?",
      answer:
        "Yes. They solve different problems and work well together. Keep your favorite client for reading and sending, and let GAIA handle the layer underneath: triaging urgency, drafting replies, extracting action items, and chasing follow-ups across your inbox, calendar, and task tools.",
    },
    {
      question: "Is GAIA open source?",
      answer:
        "GAIA is source-available, not open source: the full code is public under the PolyForm Noncommercial license, which lets you read it and self-host it for personal, noncommercial use. The hosted service at heygaia.io is a paid subscription.",
    },
  ],
  comparisonsTitle: "Every email comparison",
  alternativesTitle: "Every email alternative guide",
};

/**
 * The Effect branch's copy: `BestHubConfig`'s intro is React nodes, so the port
 * needs the same strings as inline runs. The copy is written above once for the
 * React hub; a change here has to land in both.
 */
const EFFECT_INTRO: BestAssistantHubProps["intro"] = [
  {
    runs: [
      {
        text: "Every email tool promises inbox zero. Most of them deliver a faster way to do the same work yourself: keyboard shortcuts, smart folders, AI compose. The inbox still fills, and you still empty it.",
      },
    ],
  },
  {
    runs: [
      {
        text: "That is the test behind this ranking. We looked at the AI email assistants people actually use, from Superhuman and SaneBox to Shortwave, Missive, and Spark, and asked one question: how much of your inbox does it handle without you? Tools that only speed you up rank below tools that take the work away.",
      },
    ],
  },
  {
    runs: [
      {
        text: "GAIA is our pick, and yes, we make it. It sits at number one for one reason: it is the only assistant on this list that triages urgency, drafts replies, creates tasks from threads, and chases follow-ups on its own. Every competitor below is described in its own words from our published comparisons, each linked so you can verify every claim.",
      },
    ],
  },
];

const EFFECT_USE_CASES: BestAssistantHubProps["useCaseSections"] = [];

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export function generateMetadata(): Metadata {
  return generateBestHubMetadata(CONFIG);
}

type BestHubData = Awaited<ReturnType<typeof loadBestHubData>>;

/**
 * Everything `BestAssistantHub` derives from its config and the comparison
 * data, resolved once for the port so both branches render one snapshot.
 */
function effectContent(data: BestHubData): BestAssistantHubProps {
  const { ranked, listedComparisons, listedAlternatives } = data;

  return {
    breadcrumbName: CONFIG.breadcrumbName,
    heading: fillCurrentYear(CONFIG.heading),
    subheading: CONFIG.subheading,
    intro: EFFECT_INTRO,
    tableTitle: CONFIG.tableTitle,
    tableAriaLabel: CONFIG.tableAriaLabel,
    tableRows: [
      {
        rank: "1",
        assistant: "GAIA (our pick)",
        bestFor: CONFIG.gaiaBestFor,
        take: CONFIG.gaiaTake,
      },
      ...ranked.map((pick, index) => ({
        rank: String(index + 2),
        assistant: pick.data.name,
        bestFor: CONFIG.bestFor[pick.data.slug] ?? pick.data.tagline,
        take: CONFIG.shortVersion[pick.data.slug] ?? pick.data.tagline,
      })),
    ],
    pickBody: CONFIG.pickBody,
    pickLinks: [
      {
        href: canonicalHref(CONFIG.pickCompareHref),
        label: CONFIG.pickCompareLabel,
      },
      {
        href: canonicalHref(CONFIG.pickAlternativeHref),
        label: CONFIG.pickAlternativeLabel,
      },
    ],
    useCaseSections: EFFECT_USE_CASES,
    runnersUp: ranked.map((pick) =>
      pick.alternativeHref === undefined
        ? {
            slug: pick.data.slug,
            name: pick.data.name,
            tagline: pick.data.tagline,
            description: pick.data.description,
            verdict: pick.data.verdict,
            compareHref: pick.compareHref,
          }
        : {
            slug: pick.data.slug,
            name: pick.data.name,
            tagline: pick.data.tagline,
            description: pick.data.description,
            verdict: pick.data.verdict,
            compareHref: pick.compareHref,
            alternativeHref: pick.alternativeHref,
          },
    ),
    faqs: CONFIG.faqs,
    comparisonsTitle: CONFIG.comparisonsTitle,
    comparisonOrder: [...CATEGORY_ORDER],
    comparisons: listedComparisons.map((comparison) => ({
      slug: comparison.slug,
      name: comparison.name,
      tagline: comparison.tagline,
      category: COMPARISON_CATEGORIES[comparison.slug] ?? "Other",
    })),
    alternativesTitle: CONFIG.alternativesTitle,
    alternativeOrder: [...CATEGORY_ORDER],
    alternatives: listedAlternatives.map((alternative) => ({
      slug: alternative.slug,
      name: alternative.name,
      tagline: alternative.tagline,
      category: COMPARISON_CATEGORIES[alternative.slug] ?? "Other",
    })),
    siblings: MARKETING_PAGES.filter(
      (page) =>
        page.path.startsWith("/best-ai-") && page.path !== CONFIG.pagePath,
    ).map((page) => ({
      path: page.path,
      title: page.title,
      description: page.description,
    })),
  };
}

interface BestAiEmailAssistantPageProps {
  readonly searchParams: Promise<{ effect?: string }>;
}

export default async function BestAiEmailAssistantPage({
  searchParams,
}: BestAiEmailAssistantPageProps) {
  if (EFFECT_UI_ENABLED) {
    const { effect } = await searchParams;
    if (effect === "1") {
      const data = await loadBestHubData(CONFIG);
      const pageUrl = `${siteConfig.url}${CONFIG.pagePath}`;
      const breadcrumbs = [
        { name: "Home", url: siteConfig.url },
        { name: CONFIG.breadcrumbName, url: pageUrl },
      ];

      return (
        <>
          <JsonLd
            data={[
              generateWebPageSchema(
                fillCurrentYear(CONFIG.pageTitle),
                CONFIG.pageDescription,
                pageUrl,
                breadcrumbs,
              ),
              generateBreadcrumbSchema(breadcrumbs),
              generateItemListSchema([
                { name: "GAIA (our pick)", url: siteConfig.url },
                ...data.ranked.map((pick) => ({
                  name: `GAIA vs ${pick.data.name}`,
                  url: `${siteConfig.url}${pick.compareHref}`,
                })),
              ]),
              generateFAQSchema(CONFIG.faqs),
              generateProductSchema(),
            ]}
          />
          <EffectMarketingBestAssistantHubBranch
            apiBaseUrl={API_BASE_URL}
            content={effectContent(data)}
          />
        </>
      );
    }
  }

  return <BestAssistantHub config={CONFIG} />;
}
