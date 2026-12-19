/**
 * Markdown for single-segment marketing pages (root guides are in families.ts):
 * hub pages list their child pages from the same data getters, and content
 * pages reuse the FAQ/copy data their HTML page renders.
 */

import { CLI_INSTALL_COMMANDS } from "@shared/cli/command-manifest";

import type { BestHubConfig } from "@/components/seo/bestAssistantHubConfig";
import { loadBestHubData } from "@/components/seo/bestAssistantHubData";
import {
  getAllAlternativeSlugs,
  getAlternative,
} from "@/features/alternatives/data/alternativesData";
import { getAllComparisons } from "@/features/comparisons/data/comparisonsData";
import {
  CONTACT_CHANNELS,
  CONTACT_SOCIALS,
} from "@/features/contact/data/contactChannels";
import { GITHUB_RELEASES_BASE } from "@/features/download/constants";
import { getAllGlossaryTerms } from "@/features/glossary/data/glossaryData";
import { getAllCombos } from "@/features/integrations/data/combosData";
import { marketplaceDirectoryPages } from "@/features/integrations/lib/marketplaceDirectoryPages";
import { marketplacePath } from "@/features/integrations/lib/marketplaceSlug";
import {
  getAllCommunityIntegrations,
  getNativeIntegrations,
} from "@/features/integrations/lib/serverMarketplaceApi";
import { CONFIG as BEST_AI_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-assistant";
import { CONFIG as BEST_AI_CALENDAR_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-calendar-assistant";
import { CONFIG as BEST_AI_EMAIL_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-email-assistant";
import { CONFIG as BEST_AI_EXECUTIVE_ASSISTANT_CONFIG } from "@/features/landing/data/bestAssistants/best-ai-executive-assistant";
import {
  BRAND_ASSET_GROUPS,
  BRAND_ASSETS_ZIP,
  BRAND_COLORS,
  BRAND_DONTS,
  BRAND_INTRO,
  BRAND_LEGAL_NOTICE,
  BRAND_NAMING,
  BRAND_USAGE_GUIDELINES,
} from "@/features/landing/data/brandContent";
import {
  CLI_FAQS,
  CLI_REFERENCE_URL,
  INSTALLER_COMMAND,
  SELFHOST_DOCS_URL,
  SELFHOST_REQUIREMENTS,
  SELFHOST_SETUP_URL,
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
import { getPlansServer } from "@/features/pricing/lib/serverPricingApi";
import { formatWholeOrCents } from "@/features/pricing/utils/money";
import { SUPPORT_REQUEST_TYPE_LABELS } from "@/features/support/constants/supportConstants";
import {
  getAllCommunityWorkflowsServer,
  getExploreWorkflowsServer,
} from "@/features/workflows/lib/serverWorkflowsApi";
import { withoutTemplateCopies } from "@/features/workflows/lib/templateCopies";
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

function workflowLine(workflow: {
  readonly title: string;
  readonly slug?: string;
  readonly description?: string;
}): string {
  const url = workflow.slug
    ? `${siteConfig.url}/use-cases/${workflow.slug}`
    : absoluteUrl("/use-cases");
  const description = workflow.description
    ? `: ${oneLine(workflow.description)}`
    : "";
  return `${link(workflow.title, url)}${description}`;
}

async function renderBestHub(config: BestHubConfig): Promise<string> {
  const { ranked, entries } = await loadBestHubData(config);
  const comparisons = ranked.map((pick) => ({
    title: pick.data.name,
    url: `${siteConfig.url}${pick.compareHref}`,
    description: pick.data.metaDescription,
  }));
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
        ["#", "Assistant", "Best for", "Short version"],
        [
          ["1", "GAIA (our pick)", config.gaiaBestFor, config.gaiaTake],
          ...entries.map((entry, index) => [
            String(index + 2),
            entry.sponsoredLabel
              ? `${entry.name} (${entry.sponsoredLabel})`
              : entry.name,
            entry.bestFor,
            entry.take,
          ]),
        ],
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
    const plans = (await getPlansServer())
      .filter((plan) => plan.amount > 0)
      .toSorted((a, b) => a.amount - b.amount);
    return document([
      `# ${title}`,
      description,
      "## Plans",
      table(
        ["Plan", "Billing", "Price", "Includes"],
        plans.map((plan) => [
          plan.name,
          plan.duration,
          formatWholeOrCents(plan.amount, plan.currency),
          plan.features.map(oneLine).join("; "),
        ]),
      ),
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
        `Desktop app for macOS (Intel and Apple Silicon), Windows and Linux: ${link("download the latest release", GITHUB_RELEASES_BASE)}`,
        `Web app: ${siteConfig.url}`,
        `Self-host with the GAIA CLI: ${siteConfig.url}/cli`,
      ]),
    ]);
  },
  marketplace: async () => {
    const { title, description } = copyFor("/marketplace");
    const [native, community] = await Promise.all([
      getNativeIntegrations(),
      getAllCommunityIntegrations(),
    ]);
    const sections = new Map<
      string,
      {
        label: string;
        items: { name: string; slug: string; description: string }[];
      }
    >();
    for (const page of marketplaceDirectoryPages(native, community)) {
      for (const section of page.sections) {
        const current = sections.get(section.id);
        if (current) {
          current.items.push(...section.items);
        } else {
          sections.set(section.id, {
            label: section.label,
            items: [...section.items],
          });
        }
      }
    }
    return document([
      `# ${title}`,
      description,
      `Browse and search the directory at ${absoluteUrl("/marketplace")}.`,
      ...[...sections.values()].flatMap((section) => [
        `## ${section.label}`,
        bulletList(
          section.items.map(
            (item) =>
              `${link(item.name, absoluteUrl(marketplacePath(item.slug)))}: ${oneLine(item.description)}`,
          ),
        ),
      ]),
    ]);
  },
  "use-cases": async () => {
    const { title, description } = copyFor("/use-cases");
    const [community, templates] = await Promise.all([
      getAllCommunityWorkflowsServer(),
      getExploreWorkflowsServer(1000),
    ]);
    const communityWorkflows = withoutTemplateCopies(
      community,
      templates,
    ).slice(0, 8);
    return document([
      `# ${title}`,
      description,
      ...(templates.length > 0
        ? ["## Official workflows", bulletList(templates.map(workflowLine))]
        : []),
      ...(communityWorkflows.length > 0
        ? [
            "## Published by the community",
            bulletList(communityWorkflows.map(workflowLine)),
          ]
        : []),
      `Run any workflow in your own account: ${absoluteUrl("/use-cases")}`,
    ]);
  },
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
  contact: async () => {
    const { title, description } = copyFor("/contact");
    return document([
      `# ${title}`,
      description,
      "## Get in touch",
      bulletList(
        CONTACT_CHANNELS.map((channel) => link(channel.label, channel.href)),
      ),
      "## Request types",
      bulletList(Object.values(SUPPORT_REQUEST_TYPE_LABELS)),
      "## Socials",
      bulletList(
        CONTACT_SOCIALS.map((social) => link(social.label, social.href)),
      ),
      `Send a message through the form at ${absoluteUrl("/contact")}.`,
    ]);
  },
  brand: async () => {
    const { title, description } = copyFor("/brand");
    return document([
      `# ${title}`,
      description,
      BRAND_INTRO.lead,
      BRAND_INTRO.note,
      `Download all assets: ${link("the-experience-company-brand-assets.zip", absoluteUrl(BRAND_ASSETS_ZIP))}`,
      "## Naming",
      bulletList(BRAND_NAMING.map((item) => `**${item.term}** ${item.body}`)),
      "## Brand assets",
      ...BRAND_ASSET_GROUPS.flatMap((group) => [
        `### ${group.heading}`,
        group.description,
        bulletList(
          group.assets.map(
            (asset) =>
              `${asset.name}: ${asset.downloadOptions
                .map(
                  (option) =>
                    `${option.format.toUpperCase()} (${absoluteUrl(option.path)})`,
                )
                .join(", ")}`,
          ),
        ),
      ]),
      "## Brand colors",
      bulletList(BRAND_COLORS.map((color) => `${color.name}: ${color.hex}`)),
      "## Usage guidelines",
      ...BRAND_USAGE_GUIDELINES.flatMap((group) => [
        `### ${group.heading}`,
        group.paragraphs.join("\n\n"),
      ]),
      "## Don'ts",
      bulletList(BRAND_DONTS),
      "## Important",
      BRAND_LEGAL_NOTICE,
      `Questions or special requests: ${absoluteUrl("/contact")}`,
    ]);
  },
  cli: async () => {
    const { title, description } = copyFor("/cli");
    return document([
      `# ${title}`,
      description,
      "## Install",
      `Run the installer:\n\n\`\`\`bash\n${INSTALLER_COMMAND}\n\`\`\``,
      `Or install the GAIA CLI with npm, pnpm or bun:\n\n${bulletList([
        `npm: \`${CLI_INSTALL_COMMANDS.npm}\``,
        `pnpm: \`${CLI_INSTALL_COMMANDS.pnpm}\``,
        `bun: \`${CLI_INSTALL_COMMANDS.bun}\``,
      ])}`,
      `Then run \`gaia up\` to download GAIA and start it. Open ${SELFHOST_SETUP_URL} to create the admin account and pick your AI provider.`,
      "## What you need",
      bulletList(
        SELFHOST_REQUIREMENTS.map(
          (item) => `${oneLine(item.label)}: ${oneLine(item.detail)}`,
        ),
      ),
      "## Documentation",
      bulletList([
        link("Self-hosting walkthrough", SELFHOST_DOCS_URL),
        link("CLI reference", CLI_REFERENCE_URL),
      ]),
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
