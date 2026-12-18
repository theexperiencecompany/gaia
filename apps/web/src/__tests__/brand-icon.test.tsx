// @vitest-environment jsdom
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import type { ImageProps } from "next/image";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { BrandIcon } from "@/components/seo/BrandIcon";
import { resolveBrandIconSrc } from "@/components/seo/brandIconSrc";
import { BRAND_LOGO_PATHS } from "@/config/brandLogos";

vi.mock("next/image", () => ({
  default: ({ src, alt, width, height, loading }: ImageProps) => (
    <span
      data-src={String(src)}
      data-alt={alt}
      data-width={String(width)}
      data-height={String(height)}
      data-loading={String(loading)}
    />
  ),
}));

describe("BrandIcon source resolution", () => {
  it("serves known tools from our local icon catalog", () => {
    expect(resolveBrandIconSrc({ slug: "notion", domain: "notion.so" })).toBe(
      "/images/icons/notion.webp",
    );
    expect(resolveBrandIconSrc({ domain: "height.app" })).toBe(
      "/images/icons/height.png",
    );
    expect(resolveBrandIconSrc({ domain: "ticktick.com" })).toBe(
      "/images/icons/ticktick.png",
    );
    expect(
      resolveBrandIconSrc({ slug: "superhuman", domain: "superhuman.com" }),
    ).toBe("/images/brands/superhuman.jpg");
  });

  it("strips protocol, www and paths before matching or fetching a favicon", () => {
    expect(
      resolveBrandIconSrc({ domain: "https://www.notion.so/product/calendar" }),
    ).toBe("/images/icons/notion.webp");
    expect(
      resolveBrandIconSrc({
        domain: "https://www.example-tool.test/some/path",
      }),
    ).toBe(
      "https://www.google.com/s2/favicons?domain=example-tool.test&sz=128",
    );
  });

  it("returns null when there is no slug or domain", () => {
    expect(resolveBrandIconSrc({})).toBeNull();
    expect(resolveBrandIconSrc({ domain: "   " })).toBeNull();
  });
});

describe("AEO brand asset coverage", () => {
  it("has an existing local icon file for every brand in the comparison and alternative data", () => {
    for (const family of ["comparisons", "alternatives"]) {
      const dir = path.join(process.cwd(), "public", "data", family);
      const slugs = JSON.parse(
        readFileSync(path.join(dir, "_slugs.json"), "utf8"),
      ) as string[];
      expect(slugs.length, family).toBeGreaterThan(0);
      for (const slug of slugs) {
        const logoPath = BRAND_LOGO_PATHS[slug];
        expect(logoPath, `${family}/${slug}`).toBeTruthy();
        expect(
          existsSync(path.join(process.cwd(), "public", logoPath.slice(1))),
          `${family}/${slug}`,
        ).toBe(true);
      }
    }
  });
});

describe("BrandIcon", () => {
  it("renders a resolved logo lazily at the requested size", () => {
    const html = renderToStaticMarkup(
      <BrandIcon name="Notion" domain="notion.so" size={24} decorative />,
    );

    expect(html).toContain('data-src="/images/icons/notion.webp"');
    expect(html).toContain('data-alt=""');
    expect(html).toContain('data-width="24"');
    expect(html).toContain('data-height="24"');
    expect(html).toContain('data-loading="lazy"');
  });

  it("keeps an accessible name when the logo stands alone", () => {
    const html = renderToStaticMarkup(
      <BrandIcon name="Notion" domain="notion.so" loading="eager" />,
    );

    expect(html).toContain('data-alt="Notion logo"');
    expect(html).toContain('data-loading="eager"');
  });

  it("falls back to an initial badge when the brand has no known domain", () => {
    const html = renderToStaticMarkup(<BrandIcon name="Unknown" />);

    expect(html).toContain('role="img"');
    expect(html).toContain('aria-label="Unknown logo"');
    expect(html).toContain(">U</span>");
  });
});
