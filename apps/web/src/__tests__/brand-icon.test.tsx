// @vitest-environment jsdom
import type { ImageProps } from "next/image";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { BrandIcon, resolveBrandIconSrc } from "@/components/seo/BrandIcon";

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
