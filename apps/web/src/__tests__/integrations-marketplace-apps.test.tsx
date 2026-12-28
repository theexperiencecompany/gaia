// @vitest-environment jsdom
/**
 * The marketplace inside the app: every category with its built-in apps and the
 * ones the server lists and pages, connected from the row. Fidelity: the typed API client is stubbed;
 * the hooks, the list and the rows are real.
 */
import { ApiError } from "@shared/api";
import type { MyIntegrationItem } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { invalidateIntegrationCaches } from "@/features/integrations/api/queryKeys";
import {
  IntegrationsList,
  type IntegrationsView,
} from "@/features/integrations/components/IntegrationsList";
import { useKeyConnectStore } from "@/stores/keyConnectStore";
import { useIntegrationModalOpen } from "@/stores/uiStore";
import { makeMyIntegration } from "./fixtures/integration";

const APPS_PATH = "/api/v1/integrations/apps";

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

/** What the server would answer: each category's first apps, and each page of the apps matching a search. */
function serve(apps: MyIntegrationItem[], pageSize = 24) {
  harness.get.mockImplementation(
    (path: string, options?: { query?: AppsQuery }) => {
      if (path === `${APPS_PATH}/categories`) {
        const names = [...new Set(apps.map((item) => item.category))];
        return Promise.resolve({
          categories: names.map((category) => {
            const inCategory = apps.filter(
              (item) => item.category === category,
            );
            return {
              category,
              total: inCategory.length,
              first: inCategory.slice(0, 6),
            };
          }),
        });
      }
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
      });
    },
  );
}

const appQueries = (): AppsQuery[] =>
  harness.get.mock.calls
    .filter(([path]) => path === APPS_PATH)
    .map(([, options]) => (options as { query: AppsQuery }).query);

interface PageProps {
  view: IntegrationsView;
  onOpen?: (integration: MyIntegrationItem) => void;
}

function Page({ view, onOpen }: Readonly<PageProps>) {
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
        onIntegrationClick={onOpen}
        searchQuery={search}
        selectedCategory={category}
        setSelectedCategory={setCategory}
        clearFilters={() => undefined}
      />
    </>
  );
}

const show = (
  view: IntegrationsView = "marketplace",
  onOpen?: PageProps["onOpen"],
) => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <Page view={view} onOpen={onOpen} />
    </QueryClientProvider>,
  );
  return client;
};

const search = (text: string) =>
  fireEvent.change(screen.getByLabelText("search"), {
    target: { value: text },
  });

beforeEach(() => {
  vi.clearAllMocks();
  // jsdom has no layout, so it leaves this out.
  Element.prototype.scrollIntoView = vi.fn();
  serve([app("attio", "Attio"), app("figjam", "FigJam", "design")]);
});

it("files an app under its category, after the built-in ones there", async () => {
  serve([app("fastmail", "Fastmail", "email-calendar"), app("attio", "Attio")]);
  show();

  const fastmail = await screen.findByText("Fastmail");
  const gmail = screen.getByText("Gmail");
  const sales = screen.getByRole("heading", { name: /^Sales\./ });
  expect(
    gmail.compareDocumentPosition(fastmail) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    fastmail.compareDocumentPosition(sales) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("shows four apps of a category, and all of them once it is opened", async () => {
  const many = Array.from({ length: 8 }, (_, n) => app(`crm${n}`, `Crm ${n}`));
  serve(many);
  show();
  await screen.findByText("Crm 3");
  expect(screen.queryByText("Crm 4")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Show all 8" }));

  expect(await screen.findByText("Crm 7")).toBeTruthy();
  expect(screen.queryByText("Gmail")).toBeNull();
  expect(appQueries()).toEqual([
    { q: "", category: "sales", offset: 0, everything: false },
  ]);
});

it("opens an app's details from its panel, added or not", async () => {
  const onOpen = vi.fn();
  show("marketplace", onOpen);

  fireEvent.click(await screen.findByText("Attio"));
  fireEvent.click(screen.getByText("Gmail"));

  expect(onOpen.mock.calls.map(([item]) => item.id)).toEqual([
    "attio",
    "gmail",
  ]);
});

it("lists a search's hits together, built-in ones first", async () => {
  serve([app("mailchimp", "Mailchimp", "marketing"), app("attio", "Attio")]);
  show();
  await screen.findByText("Attio");

  search("mail");

  await waitFor(() => expect(screen.queryByText("Attio")).toBeNull());
  const hit = await screen.findByText("Mailchimp");
  expect(screen.getByRole("heading", { name: "Results" })).toBeTruthy();
  expect(
    screen.getByText("Gmail").compareDocumentPosition(hit) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  // Debounced: the server is asked for the finished word, not each letter.
  expect(appQueries().map((query) => query.q)).toEqual(["mail"]);
});

it("puts the app named what was typed above a built-in one that only reads like it", async () => {
  const answers: Record<string, unknown> = {
    [APPS_PATH]: { items: [app("strava", "Strava")], total: 1 },
    [`${APPS_PATH}/categories`]: { categories: [] },
  };
  const mine = { integrations: [app("mistral", "Mistral API")], total: 1 };
  harness.get.mockImplementation((path: string) =>
    Promise.resolve(answers[path] ?? mine),
  );
  show();
  await screen.findByText("Mistral API");

  search("strava");

  const named = await screen.findByText("Strava");
  expect(
    named.compareDocumentPosition(screen.getByText("Mistral API")) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("says nothing matched only once the server has none either", async () => {
  show();
  await screen.findByText("Attio");

  search("zzz");

  expect(screen.queryByText('No app called "zzz"')).toBeNull();
  expect(await screen.findByText('No app called "zzz"')).toBeTruthy();
});

it("offers a category no built-in app is in", async () => {
  show();
  await screen.findByText("Attio");

  fireEvent.click(screen.getAllByText("Design")[0]);

  await waitFor(() => expect(screen.queryByText("Attio")).toBeNull());
  expect(await screen.findByText("FigJam")).toBeTruthy();
  expect(screen.queryByText("No design apps")).toBeNull();
});

it("loads the next page on Show more", async () => {
  serve([app("attio", "Attio"), app("close", "Close")], 1);
  show();
  await screen.findByText("Attio");
  fireEvent.click(screen.getAllByText("Sales")[0]);
  await waitFor(() => expect(screen.queryByText("Close")).toBeNull());

  fireEvent.click(
    await screen.findByRole("button", { name: "Show more (1 left)" }),
  );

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

it("asks for the key an app needs instead of starting a sign-in", async () => {
  const ledger = makeMyIntegration("ledger", {
    name: "Ledger",
    category: "sales",
    source: "custom",
    isPublic: true,
    creator: { name: "Ada" },
    connectMethods: [{ kind: "key", fields: [] }] as never,
  });
  serve([ledger]);
  show();
  await screen.findByText("by Ada");

  fireEvent.click(screen.getAllByRole("button", { name: "Connect" })[1]);

  expect(useKeyConnectStore.getState()).toMatchObject({
    isOpen: true,
    integration: ledger,
  });
  expect(harness.post).not.toHaveBeenCalled();
});

it("goes back from a category to every app, and starts each at the top", async () => {
  show();
  await screen.findByText("Attio");
  fireEvent.click(screen.getAllByText("Design")[0]);
  await waitFor(() => expect(screen.queryByText("Attio")).toBeNull());
  const trail = within(screen.getByRole("navigation", { name: "Breadcrumb" }));
  expect(trail.getByText("Design").getAttribute("aria-current")).toBe("page");

  fireEvent.click(trail.getByRole("button", { name: "Marketplace" }));

  expect(await screen.findByText("Attio")).toBeTruthy();
  expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(2);
});

it("offers to add an app nobody has, when a search finds none", async () => {
  show();
  await screen.findByText("Attio");
  search("zzz");
  await screen.findByText('No app called "zzz"');

  fireEvent.click(screen.getByRole("button", { name: "Add MCP server" }));

  expect(renderHook(useIntegrationModalOpen).result.current).toBe(true);
});

it("asks for the apps to add once more after a connect, however often statuses refresh", async () => {
  harness.post.mockResolvedValue({
    status: "connected",
    integrationId: "attio",
    name: "Attio",
  });
  const client = show();
  await screen.findByText("Attio");
  const summaries = () =>
    harness.get.mock.calls.filter(
      ([path]) => path === `${APPS_PATH}/categories`,
    ).length;
  expect(summaries()).toBe(1);

  fireEvent.click(screen.getAllByRole("button", { name: "Connect" })[1]);
  await waitFor(() => expect(summaries()).toBe(2));
  invalidateIntegrationCaches(client);
  invalidateIntegrationCaches(client);
  await waitFor(() => expect(client.isFetching()).toBe(0));

  expect(summaries()).toBe(2);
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

it("does not ask for apps to add on the integrations page", async () => {
  show("mine");

  expect(await screen.findByText("Nothing connected yet")).toBeTruthy();
  expect(appQueries()).toEqual([]);
});
