// @vitest-environment jsdom
import type { ImageProps } from "next/image";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { VersusLogos } from "@/components/seo/VersusLogos";

vi.mock("next/image", () => ({
  default: ({ src, alt }: ImageProps) => (
    <span data-src={String(src)} title={alt} />
  ),
}));

const toolLogoSrc = (slug: string): string | null | undefined => {
  const html = renderToStaticMarkup(
    <VersusLogos name="Tool" slug={slug} loading="lazy" />,
  );
  return new DOMParser()
    .parseFromString(html, "text/html")
    .querySelector('[title="Tool logo"]')
    ?.getAttribute("data-src");
};

describe("VersusLogos", () => {
  it("shows the tool's local logo beside GAIA's", () => {
    expect(toolLogoSrc("height")).toBe("/images/icons/height.png");
    expect(toolLogoSrc("motion")).toBe("/images/brands/motion.webp");
  });
});
