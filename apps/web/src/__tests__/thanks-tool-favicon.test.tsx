// @vitest-environment jsdom
import type { ImageProps } from "next/image";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { Tool } from "@/data/tools";
import ToolCard from "@/features/thanks/components/ToolCard";
import { flipFor } from "@/features/thanks/faviconFlip";

vi.mock("next/image", () => ({
  default: ({ src, alt, unoptimized }: ImageProps) => (
    <span
      data-src={String(src)}
      data-own-origin={String(!unoptimized)}
      title={alt}
    />
  ),
}));

const sentry: Tool = {
  name: "Sentry",
  url: "https://sentry.io",
  description: "Application monitoring.",
  category: "Monitoring & Analytics",
};

describe("ToolCard", () => {
  it("serves the favicon from our origin, so its pixels can be read and a white mark flipped on light", () => {
    const html = renderToStaticMarkup(<ToolCard tool={sentry} />);
    const favicon = new DOMParser()
      .parseFromString(html, "text/html")
      .querySelector('[title="Sentry favicon"]');

    expect(favicon?.getAttribute("data-own-origin")).toBe("true");
  });

  it("never loads a favicon from the tool's own site, even when the metadata names one", () => {
    const html = renderToStaticMarkup(
      <ToolCard
        tool={sentry}
        metadata={{
          title: "Sentry",
          description: null,
          favicon: "https://sentry.io/favicon.ico",
          website_name: "Sentry",
          website_image: null,
          url: "https://sentry.io",
        }}
      />,
    );
    const favicon = new DOMParser()
      .parseFromString(html, "text/html")
      .querySelector('[title="Sentry favicon"]')
      ?.getAttribute("data-src");

    expect(favicon).toBe(
      "https://www.google.com/s2/favicons?domain=sentry.io&sz=128",
    );
  });
});

/** A 10x10 favicon with the first `inked` pixels in one grey and the rest transparent. */
function favicon(grey: number, inked: number): Uint8ClampedArray {
  const data = new Uint8ClampedArray(400);
  for (let i = 0; i < inked * 4; i += 4) data.set([grey, grey, grey, 255], i);
  return data;
}

describe("flipFor", () => {
  it("inverts a white mark on light, where it would vanish", () => {
    expect(flipFor(favicon(255, 30))).toBe("flip-on-light");
  });

  it("inverts a black mark on dark, where it would vanish", () => {
    expect(flipFor(favicon(0, 30))).toBe("flip-on-dark");
  });

  it("leaves a solid tile alone, whatever its colour", () => {
    expect(flipFor(favicon(0, 96))).toBe("");
    expect(flipFor(favicon(255, 96))).toBe("");
  });

  it("leaves an empty favicon alone", () => {
    expect(flipFor(favicon(0, 0))).toBe("");
  });
});
