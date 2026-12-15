// @vitest-environment jsdom
/** Public blog links show a site icon for a signed-out reader, without the metadata API. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";
import MarkdownWrapper from "@/features/blog/components/MarkdownWrapper";

vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => undefined,
}));
vi.mock("@/stores/uiStore", () => ({
  useImageDialog: () => ({ openDialog: vi.fn() }),
}));

const renderPost = (content: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MarkdownWrapper content={content} />
    </QueryClientProvider>,
  );

describe("blog post links", () => {
  beforeAll(() => {
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        observe = vi.fn();
        unobserve = vi.fn();
      },
    );
  });

  it("render the site icon of an external link with no signed-in user", () => {
    renderPost("Read [the docs](https://example.com/a).");
    const icon = screen.getByAltText("Favicon");
    expect(icon.getAttribute("src")).toContain("domain%3Dexample.com");
  });

  it("render no icon for a mailto link", () => {
    renderPost("Mail [us](mailto:hi@example.com).");
    expect(screen.queryByAltText("Favicon")).toBeNull();
  });
});
