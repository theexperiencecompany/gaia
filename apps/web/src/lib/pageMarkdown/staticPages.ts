/**
 * Markdown for single-segment marketing pages (root guides are in families.ts):
 * hub pages list their child pages from the same data getters, and content
 * pages reuse the FAQ/copy data their HTML page renders.
 */

import type { BestHubConfig } from "@/components/seo/bestAssistantHubConfig";
import { loadBestHubData } from "@/components/seo/bestAssistantHubData";
import {
  getAllAlternativeSlugs,
  getAlternative,
} from "@/features/alternatives/data/alternativesData";
import { getAllComparisons } from "@/features/comparisons/data/comparisonsData";
import { getAllGlossaryTerms } from "@/features/glossary/data/glossaryData";
import { getAllCombos } from "@/features/integrations/data/combosData";
import { CONFIG as BEST_AI_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-assistant";
import { CONFIG as BEST_AI_CALENDAR_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-calendar-assistant";
import { CONFIG as BEST_AI_EMAIL_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-email-assistant";
import { CONFIG as BEST_AI_EXECUTIVE_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-executive-assistant";
import {
  CLI_FAQS,
  SELFHOST_REQUIREMENTS,
} from "@/features/landing/data/cliContent";
import {
  CAPABILITY_GROUPS,
  LIMITS,
} from "@/features/landing/data/featuresAtAGlance";
import { FEATURES } from "@/features/landing/data/featuresData";
import {
  AI_CHIEF_OF_STAFF_FAQS,
  INBOX_ZERO_FAQS,
  INBOX_ZERO_TRIAGE_STEPS,
} from "@/features/landing/data/landingFaqs";
import {
  OPEN_SOURCE_FAQS,
  SELF_HOST_STEPS,
} from "@/features/landing/data/openSourceContent";
import { getAllPersonas } from "@/features/personas/data/personasData";
import { getAllBlogPosts } from "@/lib/blog";
import { getAllFAQs } from "@/lib/faq";
import { fillCurrentYear } from "@/lib/feature-data";
import { MARKETING_PAGES } from "@/lib/marketingPages";
import { pricingFAQs } from "@/lib/page-faqs";
import { siteConfig } from "@/lib/seo";

import {
  bulletList,
  document,
  faqSection,
  link,
  numberedList,
  oneLine,
  table,
} from "./markdown";

function copyFor(path: string): { title: string; description: string } {
  const page = MARKETING_PAGES.find((candidate) => candidate.path === path);
  if (!page) throw new Error(`Missing MARKETING_PAGES entry for ${path}`);
  return page;
}

function absoluteUrl(href: string): string {
  return href.startsWith("http") ? href : `${siteConfig.url}${href}`;
}

function entryList(
  entries: readonly { title: string; url: string; description: string }[],
): string {
  return bulletList(
    entries.map(
      (entry) =>
        `${link(entry.title, entry.url)}: ${oneLine(entry.description)}`,
    ),
  );
}

async function renderHub(
  path: string,
  heading: string,
  entries: readonly { title: string; url: string; description: string }[],
): Promise<string> {
  const { description } = copyFor(path);
  return document([
    `# ${heading}`,
    description,
    entryList([...entries].sort((a, b) => a.title.localeCompare(b.title))),
  ]);
}

function simplePage(path: string): string {
  const { title, description } = copyFor(path);
  return document([
    `# ${title}`,
    description,
    `Full page: ${absoluteUrl(path)}`,
  ]);
}

async function renderBestHub(config: BestHubConfig): Promise<string> {
  const { ranked } = await loadBestHubData(config);
  const comparisons = ranked.flatMap((pick) => {
    const entry = {
      title: pick.data.name,
      url: `${siteConfig.url}${pick.compareHref}`,
      description: pick.data.metaDescription,
    };
    return [entry];
  });
  const alternatives = ranked.flatMap((pick) =>
    pick.alternativeHref
      ? [
          {
            title: `${pick.data.name} alternatives`,
            url: `${siteConfig.url}${pick.alternativeHref}`,
            description: pick.data.metaDescription,
          },
        ]
      : [],
  );
  return document(
    [
      `# ${fillCurrentYear(config.heading)}`,
      fillCurrentYear(config.subheading),
      "## GAIA (our pick)",
      config.pickBody,
      `**Best for:** ${oneLine(config.gaiaBestFor)}. ${oneLine(config.gaiaTake)}`,
      `## ${fillCurrentYear(config.tableTitle)}`,
      table(
        ["Assistant", "Best for", "Short version"],
        ranked.map((pick) => [
          pick.data.name,
          config.bestFor[pick.data.slug] ?? "",
          config.shortVersion[pick.data.slug] ?? "",
        ]),
      ),
      faqSection("FAQ", config.faqs),
      heading(comparisons, config.comparisonsTitle),
      heading(alternatives, config.alternativesTitle),
    ].filter((block) => block !== ""),
  );
}

function heading(
  entries: readonly { title: string; url: string; description: string }[],
  title: string,
): string {
  return entries.length > 0
    ? [`## ${title}`, entryList(entries)].join("\n\n")
    : "";
}

const STATIC_PAGES: Readonly<Record<string, () => Promise<string> | string>> = {
  features: async () => {
    const { title, description } = copyFor("/features");
    return document([
      `# ${title}`,
      description,
      "## At a glance",
      ...CAPABILITY_GROUPS.map(
        (group) =>
          `### ${group.heading}\n\n${bulletList(
            group.items.map(
              (item) => `${oneLine(item.text)} (${absoluteUrl(item.href)})`,
            ),
          )}`,
      ),
      `### What GAIA does not do`,
      bulletList(LIMITS),
      "## Feature pages",
      entryList(
        FEATURES.map((feature) => ({
          title: feature.title,
          url: `${siteConfig.url}/features/${feature.slug}`,
          description: feature.tagline,
        })),
      ),
    ]);
  },
  pricing: async () => {
    const { title, description } = copyFor("/pricing");
    return document([
      `# ${title}`,
      description,
      faqSection("Pricing FAQ", pricingFAQs),
    ]);
  },
  download: async () => {
    const { title, description } = copyFor("/download");
    return document([
      `# ${title}`,
      description,
      "## Where to use GAIA",
      bulletList([
        "Desktop app for macOS (Intel and Apple Silicon), Windows and Linux",
        `Web app: ${siteConfig.url}`,
        `Self-host with the GAIA CLI: ${siteConfig.url}/cli`,
      ]),
    ]);
  },
  marketplace: async () => simplePage("/marketplace"),
  "use-cases": async () => simplePage("/use-cases"),
  faq: async () =>
    document([
      `# ${copyFor("/faq").title}`,
      copyFor("/faq").description,
      faqSection("Questions", getAllFAQs()),
    ]),
  about: async () =>
    document([
      `# ${copyFor("/about").title}`,
      copyFor("/about").description,
      `Founded by ${siteConfig.founders
        .map((founder) => `${founder.name} (${founder.role})`)
        .join(" and ")}.`,
      `Full page: ${absoluteUrl("/about")}`,
    ]),
  contact: async () => simplePage("/contact"),
  brand: async () => simplePage("/brand"),
  cli: async () => {
    const { title, description } = copyFor("/cli");
    return document([
      `# ${title}`,
      description,
      "## What you need",
      bulletList(
        SELFHOST_REQUIREMENTS.map(
          (item) => `${oneLine(item.label)}: ${oneLine(item.detail)}`,
        ),
      ),
      faqSection("FAQ", CLI_FAQS),
    ]);
  },
  "open-source-ai-assistant": async () => {
    const { title, description } = copyFor("/open-source-ai-assistant");
    return document([
      `# ${title}`,
      description,
      "## Self-host in three steps",
      numberedList(
        SELF_HOST_STEPS.map(
          (step) => `${oneLine(step.name)}: ${oneLine(step.text)}`,
        ),
      ),
      faqSection("FAQ", OPEN_SOURCE_FAQS),
    ]);
  },
  "ai-chief-of-staff": async () => {
    const { title, description } = copyFor("/ai-chief-of-staff");
    return document([
      `# ${title}`,
      description,
      faqSection("FAQ", AI_CHIEF_OF_STAFF_FAQS),
    ]);
  },
  "inbox-zero-ai": async () => {
    const { title, description } = copyFor("/inbox-zero-ai");
    return document([
      `# ${title}`,
      description,
      "## How it works",
      numberedList(
        INBOX_ZERO_TRIAGE_STEPS.map(
          (step) => `${oneLine(step.name)}: ${oneLine(step.text)}`,
        ),
      ),
      faqSection("FAQ", INBOX_ZERO_FAQS),
    ]);
  },
  "best-ai-assistant": async () => renderBestHub(BEST_AI_ASSISTANT_CONFIG),
  "best-ai-email-assistant": async () =>
    renderBestHub(BEST_AI_EMAIL_ASSISTANT_CONFIG),
  "best-ai-calendar-assistant": async () =>
    renderBestHub(BEST_AI_CALENDAR_ASSISTANT_CONFIG),
  "best-ai-executive-assistant": async () =>
    renderBestHub(BEST_AI_EXECUTIVE_ASSISTANT_CONFIG),
  learn: async () =>
    renderHub(
      "/learn",
      "AI glossary",
      (await getAllGlossaryTerms()).map((term) => ({
        title: term.metaTitle,
        url: `${siteConfig.url}/learn/${term.slug}`,
        description: term.metaDescription,
      })),
    ),
  compare: async () =>
    renderHub(
      "/compare",
      "GAIA comparisons",
      (await getAllComparisons()).map((comparison) => ({
        title: comparison.metaTitle,
        url: `${siteConfig.url}/compare/${comparison.slug}`,
        description: comparison.metaDescription,
      })),
    ),
  "alternative-to": async () => {
    const slugs = await getAllAlternativeSlugs();
    const alternatives = await Promise.all(
      slugs.map(async (slug) => getAlternative(slug)),
    );
    const entries = alternatives.flatMap((alternative) =>
      alternative
        ? [
            {
              title: alternative.metaTitle,
              url: `${siteConfig.url}/alternative-to/${alternative.slug}`,
              description: alternative.metaDescription,
            },
          ]
        : [],
    );
    return renderHub("/alternative-to", "GAIA alternatives", entries);
  },
  automate: async () =>
    renderHub(
      "/automate",
      "Automate with GAIA",
      (await getAllCombos()).map((combo) => ({
        title: combo.metaTitle,
        url: `${siteConfig.url}/automate/${combo.slug}`,
        description: combo.metaDescription,
      })),
    ),
  for: async () =>
    renderHub(
      "/for",
      "Who GAIA helps",
      (await getAllPersonas()).map((persona) => ({
        title: persona.metaTitle,
        url: `${siteConfig.url}/for/${persona.slug}`,
        description: persona.metaDescription,
      })),
    ),
  blog: async () =>
    renderHub(
      "/blog",
      "GAIA blog",
      (await getAllBlogPosts(false)).map((post) => ({
        title: post.title,
        url: `${siteConfig.url}/blog/${post.slug}`,
        description: post.description,
      })),
    ),
};

/** Markdown for a single-segment marketing page (`/<segment>.md`), or undefined when none exists. */
export async function renderStaticPage(
  segment: string,
): Promise<string | undefined> {
  const render = Object.hasOwn(STATIC_PAGES, segment)
    ? STATIC_PAGES[segment]
    : undefined;
  return render ? await render() : undefined;
}
