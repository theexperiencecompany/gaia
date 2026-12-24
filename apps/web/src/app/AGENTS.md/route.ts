/**
 * GET /AGENTS.md — where an agent finds GAIA's machine-readable surfaces,
 * docs and source. Every link is checked against the route tree, docs/ and
 * the repo by page-markdown.test.ts.
 */

import { MARKDOWN_FAMILY_NAMES } from "@/lib/pageMarkdown/families";
import {
  bulletList,
  document,
  link,
  MARKDOWN_CONTENT_TYPE,
} from "@/lib/pageMarkdown/markdown";
import { markdownPath } from "@/lib/pageMarkdown/markdownPath";
import { siteConfig } from "@/lib/seo";

export const dynamic = "force-static";

const BASE_URL = siteConfig.url;
const DOCS_URL = "https://docs.heygaia.io";

const site = (path: string) => `${BASE_URL}${path}`;
const docs = (path: string) => `${DOCS_URL}${path}`;

function buildBody(): string {
  const agentsFile = `${siteConfig.links.repo}/blob/master/AGENTS.md`;
  const familyPatterns = MARKDOWN_FAMILY_NAMES.map(
    (family) => `\`${BASE_URL}/${family}/<slug>.md\``,
  ).join(", ");

  return document([
    `# ${siteConfig.short_name}`,
    `> ${siteConfig.description}`,
    `This is the marketing site and web app at ${BASE_URL}.`,
    "## Machine-readable content",
    bulletList([
      `${link("llms.txt", site("/llms.txt"))}: index of every public page with a one-line summary.`,
      `${link("llms-full.txt", site("/llms-full.txt"))}: every page in llms.txt as one markdown document.`,
      `Markdown variants: append \`.md\` to any public page URL listed in llms.txt. The homepage is ${link("index.md", site(markdownPath("/")))}; family pages are ${familyPatterns}, plus \`${BASE_URL}/features/<slug>.md\` and root guides such as \`${BASE_URL}/ai-assistant.md\`. Each variant is noindex and names its HTML page as canonical.`,
      `${link("Sitemap", site("/sitemap.xml"))}: every indexable URL, in every locale.`,
      `Feeds: ${link("site feed", site("/feed"))} and ${link("blog RSS", site("/blog/rss.xml"))}.`,
    ]),
    "## Documentation",
    bulletList([
      `${link("GAIA docs", DOCS_URL)}: using GAIA, its integrations and its bots.`,
      `${link("Adding MCP integrations", docs("/guides/adding-mcp-integrations"))}: connect MCP servers to GAIA.`,
      `${link("Self-hosting", docs("/self-hosting/overview"))}: run your own GAIA instance.`,
      `${link("CLI reference", docs("/self-hosting/cli-reference"))}: the GAIA CLI, installed with \`curl -fsSL ${BASE_URL}/install.sh | sh\` (see ${link("Install GAIA CLI", site("/cli"))}).`,
      `${link("Developer docs", docs("/developers/introduction"))}: architecture, local setup and contributing.`,
    ]),
    "## Source code",
    bulletList([
      `${link("theexperiencecompany/gaia", siteConfig.links.repo)}: the source-available monorepo behind this site, the API, the apps and the bots.`,
      `${link("AGENTS.md in the repo", agentsFile)}: setup, testing and conventions for coding agents working on the codebase.`,
    ]),
  ]);
}

export function GET(): Response {
  return new Response(buildBody(), {
    status: 200,
    headers: {
      "Content-Type": MARKDOWN_CONTENT_TYPE,
      "X-Robots-Tag": "noindex",
    },
  });
}
