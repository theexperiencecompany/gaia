/**
 * GET /llms.txt — crawler/LLM feed of GAIA's public pages.
 *
 * Previously built on next-llms-txt auto-discovery, which walks
 * `src/app/[locale]/(landing)` with fs at request time. That source tree does
 * not exist on Cloudflare Workers (OpenNext), so production returned a
 * header with zero page links. This route instead enumerates pages from the
 * same static data getters the sitemap uses — no fs in the request path, only
 * the feature-data loader (fs at build time, ASSETS binding at the edge).
 */

import { getLlmsSections, type LlmsEntry } from "@/lib/llmsIndex";
import { link, oneLine } from "@/lib/pageMarkdown/markdown";
import { siteConfig } from "@/lib/seo";

export const revalidate = 3600;

function toLine(entry: LlmsEntry): string {
  const notes = entry.notes ? `: ${oneLine(entry.notes)}` : "";
  return `- ${link(entry.name, entry.url)}${notes}`;
}

async function buildBody(): Promise<string> {
  const sections = await getLlmsSections();
  return [
    `# ${siteConfig.short_name}`,
    "",
    `> ${siteConfig.description}`,
    "",
    ...sections.flatMap(({ heading, entries }) => [
      `## ${heading}`,
      "",
      ...entries.map(toLine),
      "",
    ]),
  ].join("\n");
}

export async function GET(): Promise<Response> {
  return new Response(await buildBody(), {
    status: 200,
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
}
