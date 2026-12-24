import type { CommunityIntegrationItem } from "@gaia/shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import CommunityRoute from "@/app/integrations/community";
import { ApiError } from "@/lib/api";
import { useSessionStore } from "@/lib/session";
import { useParams, useRoute } from "../../../test/router";

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("@/lib/api", async (actual) => ({
  ...(await actual<object>()),
  api,
}));
vi.mock("./components/IntegrationIcon", () => ({
  IntegrationIcon: () => null,
}));

const shared = (name: string): CommunityIntegrationItem => ({
  integrationId: name.toLowerCase(),
  slug: `${name.toLowerCase()}-mcp`,
  name,
  description: `${name} for GAIA`,
  category: "developer",
  iconUrl: null,
  cloneCount: 1200,
  toolCount: 1,
  tools: [],
  publishedAt: null,
  creator: { name: "Grace" },
});

let mine: { id: string; status: string }[];
let community: (query: URLSearchParams) => object;

const asked = () =>
  api.get.mock.calls
    .map(([path]) => path as string)
    .filter((path) => path.startsWith("/integrations/community"))
    .map((path) => new URLSearchParams(path.split("?")[1]));

function openPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return render(
    <QueryClientProvider client={client}>
      <CommunityRoute />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useParams.setState({ slug: undefined, search: undefined });
  mine = [];
  community = () => ({
    integrations: [shared("Sentry")],
    has_more: false,
    total: 1,
  });
  api.post.mockReset();
  api.get.mockReset().mockImplementation(async (path: string) => {
    if (path === "/integrations/me") return { integrations: mine };
    if (path.startsWith("/integrations/public/"))
      return {
        ...shared("Sentry"),
        source: "custom",
        tools: [{ name: "sentry_find_issue" }],
      };
    return community(new URLSearchParams(path.split("?")[1]));
  });
  useSessionStore.getState().setSession({
    origin: "https://api.test",
    token: "gmd_ada",
    user: { id: "ada", email: "ada@example.test", name: "Ada" },
  });
});

it("shows more from where the last page ended, until there is no more", async () => {
  community = (query) =>
    query.get("offset") === "0"
      ? { integrations: [shared("Sentry"), shared("Figma")], has_more: true }
      : { integrations: [shared("Stripe")], has_more: false };
  openPage();
  fireEvent.click(await screen.findByText("Show more"));
  expect(await screen.findByTestId("community-stripe")).toBeTruthy();
  expect(screen.getByTestId("community-sentry")).toBeTruthy();
  expect(asked().at(-1)?.get("offset")).toBe("2");
  expect(screen.queryByText("Show more")).toBeNull();
});

it("carries on with the search the person came with", async () => {
  useParams.setState({ search: "errors" });
  openPage();
  await screen.findByTestId("community-sentry");
  expect(asked()[0].get("search")).toBe("errors");
});

it("asks the server once the typing pauses, not at every letter", async () => {
  openPage();
  const field = await screen.findByTestId("community-search");
  for (const value of ["s", "se", "sen"])
    fireEvent.change(field, { target: { value } });
  await waitFor(() => expect(asked().at(-1)?.get("search")).toBe("sen"));
  expect(asked()).toHaveLength(2);
});

it("adds one with the key it needs, then leads to it", async () => {
  openPage();
  fireEvent.click(await screen.findByTestId("community-sentry"));
  await screen.findByTestId("community-details");
  expect(screen.getByText("Find Issue")).toBeTruthy();
  expect(screen.getByText(/^Made by Grace, Added 1\.2k times$/i)).toBeTruthy();

  api.post.mockResolvedValueOnce({ status: "error", error: "bearer_required" });
  fireEvent.click(screen.getByText("Add"));
  fireEvent.change(await screen.findByLabelText("API key or token"), {
    target: { value: "key_1" },
  });
  api.post.mockResolvedValueOnce({ status: "connected", error: null });
  mine = [{ id: "sentry", status: "connected" }];
  fireEvent.click(screen.getByText("Add"));

  fireEvent.click(await screen.findByText("Open in your integrations"));
  expect(api.post).toHaveBeenLastCalledWith(
    "/integrations/public/sentry/add",
    expect.objectContaining({ bearer_token: "key_1", return_to: "phone" }),
  );
  expect(useRoute.getState().path).toBe("/integrations?id=sentry");
});

it("says it can't get through when offline", async () => {
  community = () => {
    throw new ApiError("offline", 0);
  };
  openPage();
  expect(await screen.findByText("I can't get through")).toBeTruthy();
});
