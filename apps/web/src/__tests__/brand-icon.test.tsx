// @vitest-environment jsdom
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import type { ImageProps } from "next/image";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { BrandIcon } from "@/components/seo/BrandIcon";
import { brandLogoPath } from "@/config/brandLogos";

vi.mock("next/image", () => ({
  default: ({ src, alt, width, height, loading, unoptimized }: ImageProps) => (
    <span
      data-optimized={String(!unoptimized)}
      data-src={String(src)}
      data-alt={alt}
      data-width={String(width)}
      data-height={String(height)}
      data-loading={String(loading)}
    />
  ),
}));

describe("brandLogoPath", () => {
  it("prefers a brand's own mark, then the shared integration catalog", () => {
    expect(brandLogoPath("superhuman")).toBe("/images/brands/superhuman.webp");
    expect(brandLogoPath("notion")).toBe("/images/icons/notion.webp");
    expect(brandLogoPath("gaia")).toBe("/brand/gaia_logo.svg");
  });

  it("has no logo for an unknown brand", () => {
    expect(brandLogoPath("not-a-brand")).toBeUndefined();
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
        const logoPath = brandLogoPath(slug) ?? "";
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
      <BrandIcon name="Notion" slug="notion" size={24} decorative />,
    );

    expect(html).toContain('data-src="/images/icons/notion.webp"');
    expect(html).toContain('data-alt=""');
    expect(html).toContain('data-width="24"');
    expect(html).toContain('data-height="24"');
    expect(html).toContain('data-loading="lazy"');
  });

  it("lets the image loader size the logo, so a 20px slot never downloads the 128px file", () => {
    const html = renderToStaticMarkup(
      <BrandIcon name="Notion" slug="notion" size={20} decorative />,
    );

    expect(html).toContain('data-optimized="true"');
  });

  it("keeps an accessible name when the logo stands alone", () => {
    const html = renderToStaticMarkup(
      <BrandIcon name="Notion" slug="notion" loading="eager" />,
    );

    expect(html).toContain('data-alt="Notion logo"');
    expect(html).toContain('data-loading="eager"');
  });

  it("falls back to an initial badge when the brand has no logo on file", () => {
    const html = renderToStaticMarkup(
      <BrandIcon name="Unknown" slug="not-a-brand" />,
    );

    expect(html).toContain('role="img"');
    expect(html).toContain('aria-label="Unknown logo"');
    expect(html).toContain(">U</span>");
  });
});
