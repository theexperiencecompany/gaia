// @vitest-environment jsdom
/**
 * The marketplace's "More apps": Composio apps the server searches and pages,
 * added and connected from the row. Fidelity: the typed API client is stubbed;
 * the hooks, the list and the rows are real.
 */
import { ApiError } from "@shared/api";
import type { MyIntegrationItem } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  IntegrationsList,
  type IntegrationsView,
} from "@/features/integrations/components/IntegrationsList";
import { makeMyIntegration } from "./fixtures/integration";

const APPS_PATH = "/api/v1/integrations/composio/apps";

const harness = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  toast: {
    loading: vi.fn(() => "toast-1"),
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    dismiss: vi.fn(),
  },
}));
vi.mock("@/lib/api/typed", () => ({
  api: { get: harness.get, post: harness.post },
}));
vi.mock("@/lib/toast", () => ({ toast: harness.toast }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: true }),
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => ({ user_id: "ada", role: "member" }),
}));
vi.mock("@/features/integrations/components/IntegrationsBanner", () => ({
  IntegrationsBanner: () => <p>banner</p>,
}));

const app = (id: string, name: string, category = "sales") =>
  makeMyIntegration(id, { name, category, available: true });

const GMAIL = app("gmail", "Gmail", "email-calendar");

interface AppsQuery {
  q?: string;
  category?: string | null;
  offset?: number;
}

/** What the server would answer: each page of the apps matching the search. */
function serve(apps: MyIntegrationItem[], pageSize = 24) {
  harness.get.mockImplementation(
    (path: string, options?: { query?: AppsQuery }) => {
      if (path !== APPS_PATH)
        return Promise.resolve({ integrations: [GMAIL], total: 1 });
      const { q = "", category, offset = 0 } = options?.query ?? {};
      const matches = apps.filter(
        (item) =>
          item.name.toLowerCase().includes(q.toLowerCase()) &&
          (!category || item.category === category),
      );
      return Promise.resolve({
        items: matches.slice(offset, offset + pageSize),
        total: matches.length,
        categories: [...new Set(apps.map((item) => item.category))],
      });
    },
  );
}

const appQueries = (): AppsQuery[] =>
  harness.get.mock.calls
    .filter(([path]) => path === APPS_PATH)
    .map(([, options]) => (options as { query: AppsQuery }).query);

function Page({ view }: Readonly<{ view: IntegrationsView }>) {
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("all");
  return (
    <>
      <input
        aria-label="search"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
      />
      <IntegrationsList
        view={view}
        searchQuery={search}
        selectedCategory={category}
        setSelectedCategory={setCategory}
        clearFilters={() => undefined}
      />
    </>
  );
}

const show = (view: IntegrationsView = "marketplace") =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <Page view={view} />
    </QueryClientProvider>,
  );

const search = (text: string) =>
  fireEvent.change(screen.getByLabelText("search"), {
    target: { value: text },
  });

beforeEach(() => {
  vi.clearAllMocks();
  serve([app("attio", "Attio"), app("figjam", "FigJam", "design")]);
});

it("lists the apps a user can add under More apps, below the catalog", async () => {
  show();

  const attio = await screen.findByText("Attio");
  expect(screen.getByText("More apps")).toBeTruthy();
  expect(
    screen.getByText("Gmail").compareDocumentPosition(attio) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("shows a search's Composio hits rather than the empty state", async () => {
  show();
  await screen.findByText("Attio");

  search("figj");

  await waitFor(() => expect(screen.queryByText("Attio")).toBeNull());
  expect(screen.getByText("FigJam")).toBeTruthy();
  expect(screen.queryByText('No app called "figj"')).toBeNull();
  // Debounced: the server is asked for the finished word, not each letter.
  expect(appQueries().map((query) => query.q)).toEqual(["", "figj"]);
});

it("says nothing matched only once neither the catalog nor Composio has it", async () => {
  show();
  await screen.findByText("Attio");

  search("zzz");

  expect(screen.queryByText('No app called "zzz"')).toBeNull();
  expect(await screen.findByText('No app called "zzz"')).toBeTruthy();
});

it("offers a category only Composio has, and asks the server for it", async () => {
  show();
  await screen.findByText("Attio");

  fireEvent.click(screen.getAllByText("Design")[0]);

  await waitFor(() => expect(screen.queryByText("Attio")).toBeNull());
  expect(screen.getByText("FigJam")).toBeTruthy();
  expect(appQueries().at(-1)?.category).toBe("design");
  expect(screen.queryByText("No design apps")).toBeNull();
});

it("loads the next page on Show more", async () => {
  serve([app("attio", "Attio"), app("close", "Close")], 1);
  show();
  await screen.findByText("Attio");
  expect(screen.queryByText("Close")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Show more (1 left)" }));

  expect(await screen.findByText("Close")).toBeTruthy();
  expect(appQueries().at(-1)?.offset).toBe(1);
});

it("adds and connects the app from its row", async () => {
  harness.post.mockResolvedValue({
    status: "connected",
    integrationId: "attio",
    name: "Attio",
  });
  serve([app("attio", "Attio")]);
  show();
  await screen.findByText("Attio");
  const connectButtons = screen.getAllByRole("button", { name: "Connect" });

  fireEvent.click(connectButtons[connectButtons.length - 1]);

  await waitFor(() =>
    expect(harness.toast.success).toHaveBeenCalledWith("Connected to Attio", {
      id: "toast-1",
    }),
  );
  expect(harness.post).toHaveBeenCalledWith(`${APPS_PATH}/{slug}/connect`, {
    path: { slug: "attio" },
    body: { redirect_path: "/", return_to: "web" },
    silent: true,
  });
});

it("says why when the user is at the limit of apps of their own", async () => {
  const message = "You can add up to 20 toolkits of your own";
  const fix = "Disconnect one you no longer use, then add this one again";
  harness.post.mockRejectedValue(
    ApiError.fromBody(422, {
      message,
      fix,
      code: "composio_toolkit_limit_reached",
    }),
  );
  serve([app("attio", "Attio")]);
  show();
  await screen.findByText("Attio");
  const connectButtons = screen.getAllByRole("button", { name: "Connect" });

  fireEvent.click(connectButtons[connectButtons.length - 1]);

  await waitFor(() =>
    expect(harness.toast.error).toHaveBeenCalledWith(message, {
      id: "toast-1",
      description: fix,
    }),
  );
  expect(harness.toast.error).toHaveBeenCalledTimes(1);
});

it("does not ask for Composio apps on the integrations page", async () => {
  show("mine");

  expect(await screen.findByText("Nothing connected yet")).toBeTruthy();
  expect(appQueries()).toEqual([]);
});
