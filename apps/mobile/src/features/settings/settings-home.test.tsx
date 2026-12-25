import { existsSync, globSync, readFileSync } from "node:fs";
import path from "node:path";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import SettingsRoute from "@/app/settings";
import { useSessionStore } from "@/lib/session";
import { useRoute } from "../../../test/router";

vi.mock("@/features/mascot/components/MascotStill", () => ({
  MascotStill: () => null,
}));
vi.mock("@/features/app-icon/icon-changer", () => ({ iconChanger: null }));
// The system's sheet: its rows are on screen while it is up.
vi.mock("@/components/card-kit/sheet", () => ({
  Sheet: ({ isOpen, children }: { isOpen: boolean; children: unknown }) =>
    isOpen ? children : null,
}));

const SRC = path.resolve(__dirname, "../..");

const account = {
  user_id: "ada",
  onboarding: {
    completed: true,
    preferences: { profession: "sales", response_style: "brief" },
  },
};

const answer = (body: unknown) =>
  new Response(JSON.stringify(body), {
    headers: { "content-type": "application/json" },
  });

function openSettings(server: typeof fetch) {
  vi.stubGlobal("fetch", server);
  useRoute.getState().go("/settings");
  useSessionStore.getState().setSession({
    origin: "https://api.test",
    token: "gmd_ada",
    user: { id: "ada", email: "ada@example.test", name: "Ada" },
  });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}
    >
      <SettingsRoute />
    </QueryClientProvider>,
  );
}

let saved: unknown[];
const server = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
  if (init?.method === "PATCH") {
    saved.push(JSON.parse(String(init.body)));
    return answer({});
  }
  return String(url).includes("subscription-status")
    ? answer({ user_id: "ada", plan_type: "free" })
    : answer(account);
});

beforeEach(() => {
  saved = [];
});

it.each([
  ["Notifications", "/settings/notifications"],
  ["Briefings", "/settings/briefings"],
  ["Postmarks", "/settings/postmarks"],
  ["Custom instructions", "/settings/instructions"],
  ["Memories", "/settings/memories"],
  ["Skills", "/settings/skills"],
  ["Integrations", "/integrations"],
  ["Chat apps", "/settings/chat-apps"],
  ["Connected apps", "/settings/connected-apps"],
  ["Usage", "/settings/usage"],
])("opens %s in one tap", (label, page) => {
  openSettings(server);
  fireEvent.click(screen.getByText(label));
  expect(useRoute.getState().path).toBe(page);
});

it("changes how GAIA replies without leaving the page, and keeps the profession", async () => {
  openSettings(server);
  fireEvent.click(await screen.findByText("Brief"));
  fireEvent.click(screen.getByText("Casual"));
  await waitFor(() =>
    expect(saved).toEqual([{ profession: "sales", response_style: "casual" }]),
  );
  expect(useRoute.getState().path).toBe("/settings");
});

// It used to say "Not set" while loading and offline, to people who had set it.
it("claims no profession is set only once it knows", async () => {
  openSettings(() => Promise.reject(new TypeError("Network request failed")));
  expect(screen.queryByText("Not set")).toBeNull();
  const profession = within(screen.getByTestId("settings-profession"));
  const retry = await profession.findByText("Couldn't load. Tap to try again.");
  expect(screen.queryByText("Not set")).toBeNull();

  vi.stubGlobal("fetch", server);
  fireEvent.click(retry);
  expect(await screen.findByText("Sales")).toBeTruthy();
});

it("has a page behind every settings link in the app", () => {
  const links = globSync("**/*.{ts,tsx}", { cwd: SRC })
    .filter((file) => !file.includes(".test."))
    .flatMap((file) => [
      ...readFileSync(path.join(SRC, file), "utf8").matchAll(
        /"(\/settings\/[a-z-]+)"/g,
      ),
    ])
    .map(([, link]) => link);
  expect(links.length).toBeGreaterThan(10);
  expect(
    links.filter((link) => !existsSync(path.join(SRC, `app${link}.tsx`))),
  ).toEqual([]);
});
