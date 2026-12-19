/**
 * GET /llms-full.txt — every page llms.txt lists, as one markdown document.
 *
 * Each page is its own `.md` variant, so an agent that reads this file once has
 * the same content it would get by following every llms.txt link.
 */

import { getLlmsSections } from "@/lib/llmsIndex";
import { MARKDOWN_CONTENT_TYPE } from "@/lib/pageMarkdown/markdown";
import { markdownPath } from "@/lib/pageMarkdown/markdownPath";
import { getPageMarkdown } from "@/lib/pageMarkdown/pageMarkdown";
import { siteConfig } from "@/lib/seo";

export const revalidate = 3600;

const PAGE_SEPARATOR = "\n\n---\n\n";

async function pageSection(url: string): Promise<string> {
  const segments = markdownPath(new URL(url).pathname)
    .slice(1, -".md".length)
    .split("/");
  const page = await getPageMarkdown(segments);
  if (!page) throw new Error(`llms.txt lists ${url}, which has no markdown`);
  return `Source: ${page.canonicalUrl}\n\n${page.body.trim()}`;
}

async function buildBody(): Promise<string> {
  const sections = await getLlmsSections();
  const pages = await Promise.all(
    sections.flatMap(({ entries }) =>
      entries.map(({ url }) => pageSection(url)),
    ),
  );
  const header = `# ${siteConfig.short_name}\n\n> ${siteConfig.description}`;
  return [header, ...pages].join(PAGE_SEPARATOR);
}

export async function GET(): Promise<Response> {
  return new Response(await buildBody(), {
    status: 200,
    headers: { "Content-Type": MARKDOWN_CONTENT_TYPE },
  });
}
