// @vitest-environment jsdom
/** The What's new card has done its job once its release was read: closing the pop-up puts it away. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WhatsNewCard } from "@/features/whats-new/components/WhatsNewCard";
import { WhatsNewModal } from "@/features/whats-new/components/WhatsNewModal";

const RELEASE = {
  id: "r1",
  title: "Daily Briefs and Quiet Hours",
  date: "2026-12-05T00:00:00.000Z",
  html: "<p>Briefs, every day.</p>",
  imageUrl: null,
  docsUrl: "https://docs.heygaia.io/release-notes",
};

afterEach(() => vi.unstubAllGlobals());

it("goes from the sidebar once its pop-up is closed, not before", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ releases: [RELEASE] }))),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WhatsNewCard />
      <WhatsNewModal />
    </QueryClientProvider>,
  );
  const dismiss = () => screen.queryByLabelText("Dismiss what's new");

  fireEvent.click(await screen.findByText(RELEASE.title));
  const close = await screen.findByLabelText("Close");
  expect(dismiss()).not.toBeNull();

  fireEvent.click(close);
  await waitFor(() => expect(dismiss()).toBeNull());
});
