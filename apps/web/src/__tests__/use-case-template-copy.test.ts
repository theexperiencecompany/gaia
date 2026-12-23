/** A community template that copies an official template canonicalizes to the template and stays out of the sitemap. */
import { beforeEach, describe, expect, it, vi } from "vitest";

const {
  getFeaturedTemplatesServer,
  getTemplateServer,
  getCommunityTemplatesServer,
  listedCommunity,
} = vi.hoisted(() => ({
  getFeaturedTemplatesServer: vi.fn(),
  getTemplateServer: vi.fn(),
  getCommunityTemplatesServer: vi.fn(),
  listedCommunity: vi.fn(),
}));

vi.mock("@/app/[locale]/(landing)/use-cases/[slug]/client", () => ({
  default: () => null,
}));

vi.mock("@/app/[locale]/(landing)/use-cases/client", () => ({
  default: (props: { community: unknown[] }) => {
    listedCommunity(props.community);
    return null;
  },
}));

vi.mock("@/features/use-cases/lib/serverTemplatesApi", () => ({
  getFeaturedTemplatesServer,
  getTemplateServer,
  getCommunityTemplatesServer,
}));

import { renderToStaticMarkup } from "react-dom/server";
import { generateMetadata } from "@/app/[locale]/(landing)/use-cases/[slug]/page";
import UseCasesPage from "@/app/[locale]/(landing)/use-cases/page";
import { SITE_URL } from "@/config/site";
import { getSitemapEntries, SITEMAP_IDS } from "@/lib/sitemapData";
import { template } from "./fixtures/template";

const official = template({
  id: "official",
  slug: "auto-draft-replies",
  title: "Auto-Draft Replies",
});
const copy = template({
  id: "copy",
  slug: "auto-draft-replies-3c3bbe",
  title: "  auto-draft replies ",
  is_featured: false,
});
const original = template({
  id: "original",
  slug: "hacker-news-digest",
  title: "Hacker News Digest",
  is_featured: false,
});

beforeEach(() => {
  getFeaturedTemplatesServer.mockReset().mockResolvedValue([official]);
  getCommunityTemplatesServer.mockReset().mockResolvedValue([copy, original]);
  listedCommunity.mockReset();
  getTemplateServer
    .mockReset()
    .mockImplementation(async (slug: string) =>
      [official, copy, original].find((each) => each.slug === slug),
    );
});

const params = (slug: string) => ({ params: Promise.resolve({ slug }) });

describe("community copies of an official template", () => {
  it("point their canonical at the template", async () => {
    const metadata = await generateMetadata(params(copy.slug));

    expect(metadata.alternates?.canonical).toBe(`/use-cases/${official.slug}`);
  });

  it("keep their own canonical when they are not a copy", async () => {
    const metadata = await generateMetadata(params(original.slug));

    expect(metadata.alternates?.canonical).toBe(`/use-cases/${original.slug}`);
  });

  it("are left out of the community sitemap", async () => {
    const entries = await getSitemapEntries(SITEMAP_IDS.COMMUNITY);

    expect(entries.map((e) => e.url)).toEqual([
      `${SITE_URL}/use-cases/${original.slug}`,
    ]);
  });

  it("are left out of the community listing, which already shows the template", async () => {
    const html = renderToStaticMarkup(await UseCasesPage());

    expect(listedCommunity).toHaveBeenCalledWith([original]);
    expect(html).not.toContain(`/use-cases/${copy.slug}`);
    expect(html).toContain(`/use-cases/${original.slug}`);
  });

  it("never crowd an older original out of the listing", async () => {
    const copies = Array.from({ length: 8 }, (_, i) => ({
      ...copy,
      id: `copy_${i}`,
      slug: `${copy.slug}-${i}`,
    }));
    const newestFirst = [...copies, original];
    getCommunityTemplatesServer.mockResolvedValue(newestFirst);

    renderToStaticMarkup(await UseCasesPage());

    expect(listedCommunity).toHaveBeenCalledWith([original]);
  });
});
