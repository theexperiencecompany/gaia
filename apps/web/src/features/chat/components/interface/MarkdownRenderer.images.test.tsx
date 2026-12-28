// @vitest-environment jsdom
/** Loading an image tells its host something, so a reply loads only the ones GAIA itself serves. */

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import MarkdownRenderer from "./MarkdownRenderer";

vi.mock("@/lib/api/baseUrl", () => ({
  apiBaseUrl: "https://api.gaia.test/api/v1",
}));

const API = "https://api.gaia.test/api/v1";
const IMAGE = `${API}/sessions/c1/artifacts/chart.png`;

const loadedImages = (container: HTMLElement) =>
  [...container.querySelectorAll("img")].map((image) => image.src);

describe("an image in a reply", () => {
  it.each([
    IMAGE,
    `${API}/sessions/c1/uploads/photo.png`,
    `${API}/blobs/u1/abc.png`,
    `${API}/browser/shots/abc/0.jpg`,
    "/images/logo.png",
  ])("shows at once when GAIA serves it: %s", (src) => {
    const { container } = render(
      <MarkdownRenderer content={`![chart](${src})`} />,
    );

    expect(loadedImages(container)).toEqual([
      new URL(src, window.location.origin).href,
    ]);
  });

  it("from another host loads only when clicked, and says which host", () => {
    const src = "https://evil.example/pixel.png?d=secret";
    const { container } = render(
      <MarkdownRenderer content={`![chart](${src})`} />,
    );
    expect(loadedImages(container)).toEqual([]);

    fireEvent.click(screen.getByRole("button", { name: /evil\.example/ }));

    expect(loadedImages(container)).toEqual([src]);
  });

  it.each([
    "/_next/image?url=https%3A%2F%2Fevil.example%2Fp.png&w=64&q=75",
    "/cdn-cgi/image/w=1/https://evil.example/p.png",
    "/ingest/e?token=evil",
    `${API}/sessions/c1/artifacts/../../../oauth/start`,
    `${API}.evil.example/blobs/u1/abc.png`,
    "https://res.cloudinary.com/evil/image/fetch/https://evil.example/p.png",
  ])(
    "does not load by itself through an address that reaches further: %s",
    (src) => {
      const { container } = render(
        <MarkdownRenderer content={`![chart](${src})`} />,
      );

      expect(loadedImages(container)).toEqual([]);
    },
  );

  it("cannot bring another host's image along as an alternative source", () => {
    const { container } = render(
      <MarkdownRenderer
        content={
          '<picture><source srcset="https://evil.example/p.png"><img src="/images/logo.png"></picture>'
        }
      />,
    );

    expect(container.querySelector("source")).toBeNull();
  });
});
