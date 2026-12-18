// @vitest-environment jsdom
import { ApiError } from "@shared/api";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RecapPage } from "@/features/browser/components/RecapPage";

const { getRecap } = vi.hoisted(() => ({ getRecap: vi.fn() }));

vi.mock("@/features/browser/api/browserApi", () => ({
  browserApi: { getRecap },
}));

function renderRecap(code: string) {
  const client = new QueryClient();
  return render(
    <QueryClientProvider client={client}>
      <RecapPage code={code} />
    </QueryClientProvider>,
  );
}

describe("a browser recap link opened on the web app", () => {
  it("plays the run's frames under the captions GAIA wrote", async () => {
    getRecap.mockResolvedValueOnce({
      frames: [
        { url: "https://cdn.test/1.jpg", caption: "Opened your AWS case" },
        { url: "https://cdn.test/2.jpg", caption: "Submitted the response" },
      ],
    });

    renderRecap("code-1");

    expect(await screen.findByText("Opened your AWS case")).toBeTruthy();
    expect(screen.getByText("Step 1 / 2")).toBeTruthy();
    expect(getRecap).toHaveBeenCalledWith("code-1");
  });

  it("enlarges a step's screenshot in the image dialog the page mounts", async () => {
    getRecap.mockResolvedValueOnce({
      frames: [
        { url: "https://cdn.test/1.jpg", caption: "Opened your AWS case" },
      ],
    });
    renderRecap("code-2");

    fireEvent.click(await screen.findByLabelText("Enlarge step 1 screenshot"));

    expect(await screen.findByAltText("Search result image")).toBeTruthy();
  });

  it("says the recap is gone when the API no longer knows its code", async () => {
    getRecap.mockRejectedValueOnce(new ApiError("Recap not found", 404));

    renderRecap("expired");

    expect(
      await screen.findByText("This recap is no longer available"),
    ).toBeTruthy();
  });
});
