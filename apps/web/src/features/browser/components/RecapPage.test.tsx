// @vitest-environment jsdom
import { ApiError } from "@shared/api";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RecapPage } from "./RecapPage";

const { getRecap } = vi.hoisted(() => ({ getRecap: vi.fn() }));
vi.mock("../api/browserApi", () => ({ browserApi: { getRecap } }));
vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@/components/browser/RecapSlideshow", () => ({
  RecapSlideshow: () => <div data-testid="slideshow" />,
}));
vi.mock("@/features/chat/components/bubbles/bot/SearchedImageDialog", () => ({
  default: () => <div data-testid="image-dialog" />,
}));

const GONE = "This recap is no longer available";

const renderPage = (client: QueryClient) =>
  render(
    <QueryClientProvider client={client}>
      <RecapPage code="abc" />
    </QueryClientProvider>,
  );

describe("RecapPage", () => {
  afterEach(cleanup);

  it("shows the expired state when a refetch finds the code gone, though frames are cached", async () => {
    getRecap.mockRejectedValue(new ApiError("gone", 404));
    const client = new QueryClient();
    client.setQueryData(["browser-recap", "abc"], {
      frames: [{ url: "https://x/1.png", caption: "one" }],
    });
    await client.invalidateQueries({ queryKey: ["browser-recap", "abc"] });

    renderPage(client);

    await waitFor(() => expect(screen.getByText(GONE)).toBeTruthy());
    expect(screen.queryByTestId("slideshow")).toBeNull();
    expect(screen.queryByTestId("image-dialog")).toBeNull();
  });

  it("shows the slideshow for a recap that loads", async () => {
    getRecap.mockResolvedValue({
      frames: [{ url: "https://x/1.png", caption: "one" }],
    });

    renderPage(new QueryClient());

    await waitFor(() => expect(screen.getByTestId("slideshow")).toBeTruthy());
    expect(screen.getByTestId("image-dialog")).toBeTruthy();
  });
});
