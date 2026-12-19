// @vitest-environment jsdom
/** A signed-out blog reader gets each link's preview from the public route, so the hover card is not "No preview available". */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, waitFor } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";

const { get } = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock("@/lib/api/typed", () => ({ api: { get, post: vi.fn() } }));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => undefined,
}));
vi.mock("@/stores/uiStore", () => ({
  useImageDialog: () => ({ openDialog: vi.fn() }),
}));

import MarkdownWrapper from "@/features/blog/components/MarkdownWrapper";

const REPO = "https://github.com/heygaia/gaia";

describe("blog link previews", () => {
  beforeAll(() => {
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(private callback: IntersectionObserverCallback) {}
        observe() {
          this.callback(
            [{ isIntersecting: true } as IntersectionObserverEntry],
            this as unknown as IntersectionObserver,
          );
        }
        unobserve = vi.fn();
        disconnect = vi.fn();
      },
    );
  });

  it("asks the public link-preview route for a linked repo", async () => {
    get.mockResolvedValue({
      url: REPO,
      title: "heygaia/gaia",
      description: "Your proactive personal AI assistant",
      website_name: "GitHub",
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MarkdownWrapper content={`Read [the repo](${REPO}).`} />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(get).toHaveBeenCalledWith(
        "/api/v1/link-preview",
        expect.objectContaining({ query: { url: REPO } }),
      ),
    );
  });
});
