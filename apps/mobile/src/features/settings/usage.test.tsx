import type {
  ActivityDay,
  UsageActivityResponse,
  UsageHistoryEntry,
  UsageSummary,
} from "@gaia/shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Share } from "react-native";
import { beforeEach, expect, it, vi } from "vitest";
import UsageRoute from "@/app/settings/usage";

const get = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (actual) => ({
  ...(await actual<object>()),
  api: { get },
}));

const NOW = new Date("2026-12-10T12:00:00Z");
const DAY_MS = 86_400_000;

const period = (used: number, limit: number) => ({
  used,
  limit,
  percentage: (used / limit) * 100,
  remaining: 0,
  reset_time: "2027-01-01T00:00:00Z",
});
const summary: UsageSummary = {
  user_id: "ada",
  plan_type: "pro",
  primary_feature: "chat",
  last_updated: NOW.toISOString(),
  budget: {
    daily: { percentage: 80, reset_time: "2026-12-11T00:00:00Z" },
    monthly: { percentage: 12, reset_time: "2027-01-04T00:00:00Z" },
    per_request_token_ceiling: 2_000_000,
  },
  features: {
    chat: {
      title: "Chat",
      description: "",
      upgrade: { day: 0, month: 0 },
      periods: { month: period(50, 1_000_000) },
    },
    web_search: {
      title: "Web search",
      description: "Looks things up on the web",
      upgrade: { day: 0, month: 0 },
      periods: { day: period(3, 200), month: period(25, 20) },
    },
  },
};
const chatUsed = (used: number) => ({ used, limit: 0, percentage: 0 });
const history: UsageHistoryEntry[] = [
  {
    date: "2026-12-08T10:00:00Z",
    plan_type: "pro",
    features: {
      chat: {
        title: "Chat",
        periods: { day: chatUsed(30), month: chatUsed(40) },
      },
    },
  },
];
/** The last 40 days, the first of them the busiest. */
const activity: UsageActivityResponse = {
  days: Array.from({ length: 40 }, (_, index): ActivityDay => {
    const isFirst = index === 0;
    return {
      date: new Date(NOW.getTime() - (39 - index) * DAY_MS)
        .toISOString()
        .slice(0, 10),
      count: isFirst ? 90 : 2,
      tokens: 1000,
      input_tokens: 900,
      output_tokens: 100,
      cached_tokens: 700,
      reasoning_tokens: 0,
    };
  }),
  percentile: null,
  streak: 6,
  tier: null,
  total: 168,
  total_tokens: 40_000,
};

let failing: string[];
const answer = async (path: string) => {
  if (failing.some((part) => path.includes(part))) throw new Error("offline");
  if (path.includes("history")) return history;
  if (path.includes("activity")) return activity;
  return summary;
};

const open = async () => {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}
    >
      <UsageRoute />
    </QueryClientProvider>,
  );
  await act(() => vi.advanceTimersByTimeAsync(0));
};

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  failing = [];
  get.mockImplementation(answer);
  return () => vi.useRealTimers();
});

it("shows the month so far, and where it is heading", async () => {
  await open();
  expect(screen.getByText("50 messages")).toBeTruthy();
  expect(
    screen.getByText("so far. At this pace, about 155 by Dec 31."),
  ).toBeTruthy();
  expect(screen.getByText("of 10 days")).toBeTruthy();
  // Half the day has gone and most of its allowance with it; the month is fine.
  expect(screen.getAllByText(/^At this pace it runs out/)).toHaveLength(1);
});

it("reads the day under a finger, and what its tokens were made of", async () => {
  await open();
  expect(screen.getByText("60 actions")).toBeTruthy();
  const [, days] = screen.getAllByTestId("usage-plot");
  fireEvent.pointerDown(days);
  expect(screen.getByText("2 actions")).toBeTruthy();
  expect(screen.getByText("on Nov 11")).toBeTruthy();

  fireEvent.click(screen.getByText("Tokens"));
  expect(screen.getByText("1k tokens")).toBeTruthy();
  expect(screen.getByText("of which cached")).toBeTruthy();
  expect(screen.queryByText("of which reasoning")).toBeNull();

  // Another range has other days: none of them was touched.
  fireEvent.click(screen.getByText("Week"));
  expect(screen.getByText("in the last week")).toBeTruthy();
});

it("reads a day of the year when it is tapped", async () => {
  await open();
  // Sunday, November 1, the first day there is.
  fireEvent.click(screen.getByTestId("usage-heatmap"), {
    clientX: 5,
    clientY: 20,
  });
  expect(screen.getByText("90 actions · 1k tokens · Sun, Nov 1")).toBeTruthy();
});

it("shares only what is true of them", async () => {
  const share = vi.spyOn(Share, "share");
  await open();
  fireEvent.click(screen.getByLabelText("Share your activity"));
  expect(share).toHaveBeenCalledWith({
    message:
      "I'm building my streak on GAIA, a 6-day streak. Meet your proactive AI assistant. https://heygaia.io",
  });
});

it("says what a tool does, and lets one be over its limit", async () => {
  await open();
  fireEvent.click(screen.getAllByText("Month").at(-1) as HTMLElement);
  expect(screen.getByText("25 of 20")).toBeTruthy();
  fireEvent.click(screen.getByText("Web search"));
  expect(screen.getByText("Looks things up on the web")).toBeTruthy();
});

it("shows the rest of the page when one part does not load, and tries it again", async () => {
  failing = ["activity"];
  await open();
  expect(screen.getByText("50 messages")).toBeTruthy();
  expect(screen.queryByText("Day by day")).toBeNull();

  failing = [];
  fireEvent.click(screen.getByText("Couldn't load your activity"));
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText("Day by day")).toBeTruthy();
});
