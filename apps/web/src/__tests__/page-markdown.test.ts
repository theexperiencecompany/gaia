/** Markdown variants (/<path>.md, served by /md/[...path]) mirror their HTML page's data, stay out of the index, and exist only for covered pages. */
import { existsSync } from "node:fs";
import path from "node:path";
import { describe, expect, it, vi } from "vitest";

import { GET as getAgentsMd } from "@/app/AGENTS.md/route";
import { GET as getLlms } from "@/app/llms.txt/route";
import { GET as getLlmsFull } from "@/app/llms-full.txt/route";
import { GET as getMarkdown } from "@/app/md/[...path]/route";
import { getAlternative } from "@/features/alternatives/data/alternativesData";
import {
  getAllComparisonSlugs,
  getComparison,
} from "@/features/comparisons/data/comparisonsData";
import { GITHUB_RELEASES_BASE } from "@/features/download/constants";
import {
  getAllGlossaryTermSlugs,
  getGlossaryTerm,
} from "@/features/glossary/data/glossaryData";
import { getGuide } from "@/features/guides/data/guidesData";
import { getCombo } from "@/features/integrations/data/combosData";
import {
  CLI_REFERENCE_URL,
  SELFHOST_DOCS_URL,
} from "@/features/landing/data/cliContent";
import { FEATURES } from "@/features/landing/data/featuresData";
import { FEATURED_PERSONAS } from "@/features/personas/data/featuredPersonas";
import { getPersona } from "@/features/personas/data/personasData";
import { getBlogPost } from "@/lib/blog";
import { getAllFAQs, homepageFAQs } from "@/lib/faq";
import { MARKETING_PAGES } from "@/lib/marketingPages";
import { pricingFAQs } from "@/lib/page-faqs";
import { siteConfig } from "@/lib/seo";

vi.mock("@/features/integrations/lib/serverMarketplaceApi", () => ({
  getNativeIntegrations: async () => [
    {
      integrationId: "gmail",
      slug: "gmail",
      name: "Gmail",
      description: "Read, draft and send email.",
      category: "email",
      iconUrl: null,
      cloneCount: 0,
      toolCount: 0,
      tools: [],
      publishedAt: null,
      creator: null,
      source: "platform",
    },
  ],
  getAllCommunityIntegrations: async () => [
    {
      integrationId: "notion",
      slug: "notion-mcp",
      name: "Notion MCP",
      description: "Search and update Notion pages.",
      category: "productivity",
      iconUrl: null,
      cloneCount: 0,
      toolCount: 0,
      tools: [],
      publishedAt: null,
      creator: null,
    },
  ],
  getWrittenPages: async () => [],
}));

vi.mock("@/features/pricing/lib/serverPricingApi", () => ({
  getPlansServer: async () => [
    {
      id: "pro-monthly",
      name: "Pro",
      duration: "monthly",
      amount: 3000,
      currency: "USD",
      features: ["Unlimited workflows", "Every integration"],
      plan_type: "pro",
    },
    {
      id: "free",
      name: "Free",
      duration: "monthly",
      amount: 0,
      currency: "USD",
      features: [],
      plan_type: "free",
    },
  ],
}));

vi.mock("@/features/workflows/lib/serverWorkflowsApi", () => ({
  getExploreWorkflowsServer: async () => [
    {
      title: "Morning briefing",
      slug: "morning-briefing",
      description: "A daily summary of email and calendar.",
      categories: ["featured"],
    },
  ],
  getAllCommunityWorkflowsServer: async () => [
    {
      title: "Slack standup",
      slug: "slack-standup",
      description: "Post a standup reminder to Slack.",
      categories: ["community"],
    },
  ],
}));

const BASE_URL = siteConfig.url;
const APP_DIR = path.join(process.cwd(), "src", "app");
const LANDING_DIR = path.join(APP_DIR, "[locale]", "(landing)");
const DOCS_DIR = path.join(process.cwd(), "..", "..", "docs");
const REPO_ROOT = path.join(process.cwd(), "..", "..");

/** Request the markdown variant of a page path, as the `/:path+.md` rewrite hands it to the route. */
function fetchMarkdown(pagePath: string): Promise<Response> {
  const segments = pagePath.split("/").filter(Boolean);
  return getMarkdown(new Request(`${BASE_URL}/${pagePath}.md`), {
    params: Promise.resolve({ path: segments }),
  });
}

async function expectMarkdownFor(
  pagePath: string,
  htmlUrl: string,
): Promise<string> {
  const response = await fetchMarkdown(pagePath);
  expect(response.status).toBe(200);
  expect(response.headers.get("Content-Type")).toBe(
    "text/markdown; charset=utf-8",
  );
  expect(response.headers.get("X-Robots-Tag")).toBe("noindex");
  expect(response.headers.get("Link")).toBe(`<${htmlUrl}>; rel="canonical"`);
  return response.text();
}

describe("GET /<path>.md", () => {
  it("renders the homepage from its description and visible FAQ", async () => {
    const body = await expectMarkdownFor("index", BASE_URL);
    expect(body.startsWith(`# ${siteConfig.short_name}\n`)).toBe(true);
    expect(body).toContain(siteConfig.description);
    for (const faq of homepageFAQs) {
      expect(body).toContain(`### ${faq.question}\n\n${faq.answer}`);
    }
    expect(body).toContain(`](${BASE_URL}/pricing)`);
  });

  it("renders a comparison from its data", async () => {
    const data = await getComparison("chatgpt");
    if (!data) throw new Error("fixture comparison missing");
    const body = await expectMarkdownFor(
      "compare/chatgpt",
      `${BASE_URL}/compare/chatgpt`,
    );
    expect(body.startsWith(`# GAIA vs ${data.name}\n`)).toBe(true);
    expect(body).toContain("## Feature Comparison");
    expect(body).toContain(
      `| ${data.rows[0].feature} | ${data.rows[0].gaia} | ${data.rows[0].competitor} |`,
    );
    expect(body).toContain(`## Where ${data.name} Excels`);
    expect(body).toContain(`- ${data.gaiaAdvantages[0]}`);
    expect(body).toContain(data.verdict.split("\n\n")[0]);
    expect(body).toContain(`### ${data.faqs[0].question}`);
  });

  it("renders an alternative from its data", async () => {
    const data = await getAlternative("notion");
    if (!data) throw new Error("fixture alternative missing");
    const body = await expectMarkdownFor(
      "alternative-to/notion",
      `${BASE_URL}/alternative-to/notion`,
    );
    expect(body).toContain(`# Best ${data.name} Alternative`);
    expect(body).toContain(data.tagline);
    expect(body).toContain(`${data.gaiaFitScore}/5`);
    expect(body).toContain(`1. ${data.migrationSteps[0]}`);
    expect(body).toContain(`- ${data.painPoints[0]}`);
    expect(body).toContain(`### ${data.faqs[0].question}`);
  });

  it("renders a glossary term from its data", async () => {
    const data = await getGlossaryTerm("ai-agent");
    if (!data) throw new Error("fixture term missing");
    const body = await expectMarkdownFor(
      "learn/ai-agent",
      `${BASE_URL}/learn/ai-agent`,
    );
    expect(body.startsWith(`# ${data.term}\n`)).toBe(true);
    expect(body).toContain(data.definition);
    expect(body).toContain(`## Understanding ${data.term}`);
    expect(body).toContain(`## How GAIA Uses ${data.term}`);
  });

  it("never says GAIA uses a product it is compared with", async () => {
    const compared = new Set(await getAllComparisonSlugs());
    // The inbox-zero term is the method, not the app of that name.
    const products = (await getAllGlossaryTermSlugs()).filter(
      (slug) => compared.has(slug) && slug !== "inbox-zero",
    );
    expect(products).toContain("openai-dots");
    for (const slug of products) {
      const data = await getGlossaryTerm(slug);
      const body = await (await fetchMarkdown(`learn/${slug}`)).text();
      expect(body, slug).not.toContain("## How GAIA Uses");
      expect(body, slug).toContain(`## GAIA vs ${data?.term}`);
    }
  });

  it("links a glossary term to the guide that targets the same query", async () => {
    const guide = await getGuide("ai-assistant");
    const body = await expectMarkdownFor(
      "learn/ai-assistant",
      `${BASE_URL}/learn/ai-assistant`,
    );
    expect(body).toContain(`[${guide.heading}](${BASE_URL}/ai-assistant)`);
  });

  it("renders an automation combo from its data", async () => {
    const data = await getCombo("gmail-slack");
    if (!data) throw new Error("fixture combo missing");
    const body = await expectMarkdownFor(
      "automate/gmail-slack",
      `${BASE_URL}/automate/gmail-slack`,
    );
    expect(body).toContain(
      `# Automate ${data.toolA} + ${data.toolB} with GAIA`,
    );
    expect(body).toContain(
      `## ${data.useCases.length} things you can automate`,
    );
    expect(body).toContain(`### ${data.useCases[0].title}`);
    expect(body).toContain(`### 1. ${data.howItWorks[0].step}`);
  });

  it("renders a blog post from its MDX source", async () => {
    const post = await getBlogPost("how-tool-calling-works");
    if (!post) throw new Error("fixture post missing");
    const body = await expectMarkdownFor(
      "blog/how-tool-calling-works",
      `${BASE_URL}/blog/how-tool-calling-works`,
    );
    expect(body.startsWith(`# ${post.title}\n`)).toBe(true);
    expect(body).toContain(post.authors[0].name);
    expect(body).toContain(post.content.trim().split("\n\n")[0]);
  });

  it("renders a root guide from its data, including the answer first", async () => {
    const data = await getGuide("ai-assistant-like-jarvis");
    const body = await expectMarkdownFor(
      "ai-assistant-like-jarvis",
      `${BASE_URL}/ai-assistant-like-jarvis`,
    );
    expect(body.startsWith(`# ${data.heading}\n`)).toBe(true);
    expect(body).toContain(data.answer);
    expect(body).toContain(`## ${data.sections[0].heading}`);
    expect(body).toContain(data.sections[0].paragraphs[0]);
    expect(body).toContain(`### ${data.faqs[0].question}`);
    expect(body).toContain(`](${BASE_URL}/best-ai-assistant)`);
  });

  it("renders the ai-assistant guide at the site root", async () => {
    const data = await getGuide("ai-assistant");
    const body = await expectMarkdownFor(
      "ai-assistant",
      `${BASE_URL}/ai-assistant`,
    );
    expect(body.startsWith(`# ${data.heading}\n`)).toBe(true);
    expect(body).toContain(data.answer);
    expect(body).toContain(`## ${data.limits?.heading}`);
  });

  it("renders a persona page from its data", async () => {
    const data = await getPersona("students");
    if (!data) throw new Error("fixture persona missing");
    const body = await expectMarkdownFor(
      "for/students",
      `${BASE_URL}/for/students`,
    );
    expect(body.startsWith(`# ${data.title}\n`)).toBe(true);
    expect(body).toContain(data.intro);
    expect(body).toContain(`- ${data.painPoints[0]}`);
    expect(body).toContain(`### ${data.howGaiaHelps[0].title}`);
  });

  it("renders a featured role from the copy its bespoke page shows", async () => {
    const featured = FEATURED_PERSONAS["startup-founders"];
    const body = await expectMarkdownFor(
      "for/startup-founders",
      `${BASE_URL}/for/startup-founders`,
    );
    expect(body.startsWith(`# ${featured.breadcrumbName}\n`)).toBe(true);
    expect(body).toContain(featured.schemaDescription);
    expect(body).toContain(`### ${featured.faqs[0].question}`);
  });

  it("renders a feature page from its data", async () => {
    const feature = FEATURES[0];
    const body = await expectMarkdownFor(
      `features/${feature.slug}`,
      `${BASE_URL}/features/${feature.slug}`,
    );
    expect(body.startsWith(`# ${feature.headline}\n`)).toBe(true);
    expect(body).toContain(`### ${feature.benefits[0].title}`);
  });

  it("renders static marketing pages from the data and FAQ copy they share with the HTML page", async () => {
    const pricing = await expectMarkdownFor("pricing", `${BASE_URL}/pricing`);
    expect(pricing).toContain(
      `# ${MARKETING_PAGES.find((p) => p.path === "/pricing")?.title}`,
    );
    expect(pricing).toContain(`### ${pricingFAQs[0].question}`);
    expect(pricing).toContain(
      "| Pro | monthly | $30 | Unlimited workflows; Every integration |",
    );
    expect(pricing).not.toContain("| Free |");
    const download = await expectMarkdownFor(
      "download",
      `${BASE_URL}/download`,
    );
    expect(download).toContain(`](${GITHUB_RELEASES_BASE})`);
    const faq = await expectMarkdownFor("faq", `${BASE_URL}/faq`);
    expect(faq).toContain(`### ${getAllFAQs()[0].question}`);
    const best = await expectMarkdownFor(
      "best-ai-assistant",
      `${BASE_URL}/best-ai-assistant`,
    );
    expect(best).toContain("## GAIA (our pick)");
    expect(best).toMatch(/^\| 1 \| GAIA \(our pick\) \|/m);
    expect(best).toMatch(/^\| 2 \| /m);
    const marketplace = await expectMarkdownFor(
      "marketplace",
      `${BASE_URL}/marketplace`,
    );
    expect(marketplace).toContain("## Built by GAIA");
    expect(marketplace).toContain(`[Gmail](${BASE_URL}/marketplace/gmail)`);
    expect(marketplace).toContain("[Notion MCP]");
    const useCases = await expectMarkdownFor(
      "use-cases",
      `${BASE_URL}/use-cases`,
    );
    expect(useCases).toContain("## Official workflows");
    expect(useCases).toContain(
      `[Morning briefing](${BASE_URL}/use-cases/morning-briefing)`,
    );
    expect(useCases).toContain("## Published by the community");
    const contact = await expectMarkdownFor("contact", `${BASE_URL}/contact`);
    expect(contact).toContain(
      "[contact@heygaia.io](mailto:contact@heygaia.io)",
    );
    const brand = await expectMarkdownFor("brand", `${BASE_URL}/brand`);
    expect(brand).toContain("Primary Blue: #00BBFF");
    expect(brand).toContain("/brand/gaia_logo.svg");
    const cli = await expectMarkdownFor("cli", `${BASE_URL}/cli`);
    expect(cli).toContain("curl -fsSL https://heygaia.io/install.sh | sh");
    expect(cli).toContain("npm install -g @heygaia/cli");
    expect(cli).toContain(SELFHOST_DOCS_URL);
    expect(cli).toContain(CLI_REFERENCE_URL);
  });

  it("renders a hub page listing its children", async () => {
    const body = await expectMarkdownFor("learn", `${BASE_URL}/learn`);
    const term = await getGlossaryTerm("ai-agent");
    if (!term) throw new Error("fixture term missing");
    expect(body).toContain(
      `- [${term.metaTitle}](${BASE_URL}/learn/${term.slug}): ${term.metaDescription}`,
    );
  });

  it("serves every llms.txt page's markdown in one llms-full.txt", async () => {
    const index = await (await getLlms()).text();
    const urls = [...index.matchAll(/\]\((https:\/\/heygaia\.io[^)]*)\)/g)].map(
      (match) => match[1],
    );
    const response = await getLlmsFull();
    expect(response.headers.get("Content-Type")).toContain("text/markdown");
    const full = await response.text();
    const sources = new Set(
      [...full.matchAll(/^Source: (\S+)$/gm)].map((match) => match[1]),
    );
    expect(urls.filter((url) => !sources.has(url))).toEqual([]);
    const guide = await getGuide("ai-assistant");
    expect(full).toContain(`# ${guide.heading}`);
    expect(full).toContain(guide.answer);
  });

  it("has a markdown variant for every public page listed in llms.txt", async () => {
    const body = await (await getLlms()).text();
    const paths = [...body.matchAll(/\]\((https:\/\/heygaia\.io[^)]*)\)/g)]
      .map((match) => new URL(match[1]).pathname)
      .filter((pathname) => pathname !== "/");
    expect(paths.length).toBeGreaterThan(500);
    const missing: string[] = [];
    for (const pathname of paths) {
      const response = await fetchMarkdown(
        pathname === "/" ? "index" : pathname.slice(1),
      );
      if (response.status !== 200)
        missing.push(`${pathname}: ${response.status}`);
    }
    expect(missing).toEqual([]);
  });

  it.each([
    ["an unknown page", "not-a-real-page"],
    ["an unknown slug", "compare/not-a-real-tool"],
    ["a consolidated victim that 308s", "compare/sunsama"],
    ["a path that escapes the data directory", "compare/../glossary/ai-agent"],
    ["a nested path under a family", "compare/chatgpt/extra"],
  ])("404s for %s", async (_label, pagePath) => {
    const response = await fetchMarkdown(pagePath);
    expect(response.status).toBe(404);
  });
});

/** Whether a same-site path is served: a markdown variant, an app route, or a landing page. */
async function siteRouteResolves(pathname: string): Promise<boolean> {
  if (pathname.endsWith(".md")) {
    const response = await fetchMarkdown(pathname.slice(1, -".md".length));
    return response.status === 200;
  }
  if (pathname === "/sitemap.xml") {
    return existsSync(path.join(APP_DIR, "api", "sitemap-xml", "route.ts"));
  }
  return (
    existsSync(path.join(APP_DIR, pathname, "route.ts")) ||
    existsSync(path.join(LANDING_DIR, pathname, "page.tsx"))
  );
}

describe("GET /AGENTS.md", () => {
  it("serves markdown that is not indexed", async () => {
    const response = getAgentsMd();
    expect(response.status).toBe(200);
    expect(response.headers.get("Content-Type")).toBe(
      "text/markdown; charset=utf-8",
    );
    expect(response.headers.get("X-Robots-Tag")).toBe("noindex");
    const body = await response.text();
    expect(body.startsWith(`# ${siteConfig.short_name}\n`)).toBe(true);
  });

  it("links only to routes, docs pages and repo files that exist", async () => {
    const body = await getAgentsMd().text();
    const links = [...body.matchAll(/\]\(([^)]+)\)/g)].map((m) => m[1]);
    expect(links.length).toBeGreaterThan(8);

    for (const link of links) {
      const url = new URL(link);
      if (url.origin === BASE_URL) {
        expect(await siteRouteResolves(url.pathname), link).toBe(true);
      } else if (url.origin === "https://docs.heygaia.io") {
        const page = url.pathname === "/" ? "/introduction" : url.pathname;
        expect(existsSync(path.join(DOCS_DIR, `${page}.mdx`)), link).toBe(true);
      } else if (link.startsWith(`${siteConfig.links.repo}/blob/master/`)) {
        const file = link.slice(`${siteConfig.links.repo}/blob/master/`.length);
        expect(existsSync(path.join(REPO_ROOT, file)), link).toBe(true);
      } else {
        expect(link).toBe(siteConfig.links.repo);
      }
    }
  });
});
