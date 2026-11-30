// @vitest-environment jsdom
//
// The real settings section, hook, typed client and ApiError run against an
// in-memory stand-in for the briefing-schedule endpoint that refuses "off"
// as the API does; only the axios transport is faked.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type * as ApiClient from "@/lib/api/client";

const request = vi.fn();
const toastError = vi.fn();

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  apiauth: { request: (...args: unknown[]) => request(...args) },
  apiOrigin: "http://localhost:8000",
}));
vi.mock("@/lib/toast", () => ({
  toast: { error: (...args: unknown[]) => toastError(...args) },
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { BriefingScheduleSettings } from "@/features/settings/components/BriefingScheduleSettings";

const SCHEDULE_PATH = "/briefings/schedule";
const BRIEF_DELIVERY_WORKFLOWS_EXIST = "brief_delivery_workflows_exist";

interface StoredWorkflow {
  id: string;
  title: string;
  delivery: "now" | "brief" | "silent";
}

interface Kinds {
  daily: { enabled: boolean; days: string; hour: number; channels: string[] };
  weekly: { enabled: boolean; channels: string[] };
}

const DAILY_ONLY: Kinds = {
  daily: { enabled: true, days: "every_day", hour: 8, channels: ["email"] },
  weekly: { enabled: false, channels: ["email"] },
};

/** The stored schedule as the endpoint reports it; the stand-in keeps no quiet hours. */
function scheduleState({ daily, weekly }: Kinds) {
  return {
    daily,
    weekly,
    paused_for_plan: false,
    next_daily_brief_at: null,
    has_daily_brief: daily.enabled,
    daily_brief_lands_at: daily.enabled
      ? `${String(daily.hour).padStart(2, "0")}:17:00`
      : null,
  };
}

const bothOff = (kinds: Kinds) => !kinds.daily.enabled && !kinds.weekly.enabled;

let schedule = scheduleState(DAILY_ONLY);
let workflows: StoredWorkflow[] = [];
const putBodies: Record<string, unknown>[] = [];

const ok = (data: unknown) => ({ status: 200, data, headers: {} });

const httpFailure = (status: number, data: unknown) =>
  Object.assign(new Error(`Request failed with status code ${status}`), {
    isAxiosError: true,
    response: {
      status,
      data,
      headers: { "content-type": "application/json" },
    },
  });

/** Mirrors set_briefing_schedule: both briefs off is a 409 while a workflow is left on the brief. */
const fakeApi = async (config: {
  method: string;
  url: string;
  data?: string;
}) => {
  if (config.url.endsWith("/user/quiet-hours")) {
    return ok({ enabled: false, start_hour: 22, end_hour: 8 });
  }
  if (config.url.endsWith("/platform-links")) return ok({ platform_links: {} });
  if (config.url.endsWith("/user/chat-channel-priority")) {
    return ok({ priority: [] });
  }
  if (!config.url.endsWith(SCHEDULE_PATH)) {
    throw new Error(`unexpected request ${config.method} ${config.url}`);
  }
  if (config.method === "GET") return ok(schedule);
  const body = JSON.parse(config.data ?? "{}");
  putBodies.push(body);
  const deliveries: Record<string, "now" | "silent"> =
    body.workflow_deliveries ?? {};
  if (bothOff(body)) {
    const left = workflows.filter(
      (w) => w.delivery === "brief" && !deliveries[w.id],
    );
    if (left.length > 0) {
      throw httpFailure(409, {
        message: `${left.length} workflows send their results to your brief`,
        code: BRIEF_DELIVERY_WORKFLOWS_EXIST,
        workflows: left.map(({ id, title }) => ({ id, title })),
      });
    }
    workflows = workflows.map((w) =>
      deliveries[w.id] ? { ...w, delivery: deliveries[w.id] } : w,
    );
  }
  schedule = scheduleState(body);
  return ok(schedule);
};

const renderSettings = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <BriefingScheduleSettings />
    </QueryClientProvider>,
  );

const dailySwitch = () => screen.findByRole("switch", { name: "Daily brief" });

/** Switch off the daily brief while the weekly digest is already off: the last brief going. */
const chooseOff = async () => {
  const toggle = await dailySwitch();
  await waitFor(() => expect(toggle.hasAttribute("disabled")).toBe(false));
  fireEvent.click(toggle);
};

const BLOCKED_DIALOG = { name: /send their results to your brief/ };

const dialog = () => screen.findByRole("dialog", BLOCKED_DIALOG);

describe("turning briefs off while workflows deliver to the brief", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    schedule = scheduleState(DAILY_ONLY);
    workflows = [
      { id: "wf_news", title: "Morning news", delivery: "brief" },
      { id: "wf_prs", title: "Open PRs", delivery: "brief" },
      { id: "wf_ping", title: "Deploy pings", delivery: "now" },
    ];
    putBodies.length = 0;
    request.mockImplementation(fakeApi);
  });

  it("is blocked: briefs stay on and the dialog names each brief workflow", async () => {
    renderSettings();

    await chooseOff();

    const modal = await dialog();
    expect(
      within(modal).getByText("2 workflows send their results to your brief"),
    ).toBeTruthy();
    expect(within(modal).getByText("Morning news")).toBeTruthy();
    expect(within(modal).getByText("Open PRs")).toBeTruthy();
    expect(within(modal).queryByText("Deploy pings")).toBeNull();
    expect(
      within(modal)
        .getByRole("button", { name: "Turn off briefs" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(schedule.daily.enabled).toBe(true);
    expect(toastError).not.toHaveBeenCalled();
  });

  it("turns briefs off once every workflow has a new delivery", async () => {
    renderSettings();
    await chooseOff();
    const modal = await dialog();

    fireEvent.click(
      within(modal).getByRole("button", { name: "Set all to Tell me now" }),
    );
    const prs = within(modal).getByRole("group", {
      name: "Delivery for Open PRs",
    });
    fireEvent.click(
      within(prs).getByRole("button", { name: "Don't notify me" }),
    );
    await act(async () => {
      fireEvent.click(
        within(modal).getByRole("button", { name: "Turn off briefs" }),
      );
    });

    await waitFor(() =>
      expect(screen.queryByRole("dialog", BLOCKED_DIALOG)).toBeNull(),
    );
    expect(schedule).toEqual(
      scheduleState({
        daily: { ...DAILY_ONLY.daily, enabled: false },
        weekly: DAILY_ONLY.weekly,
      }),
    );
    expect(putBodies.at(-1)?.workflow_deliveries).toEqual({
      wf_news: "now",
      wf_prs: "silent",
    });
    expect(workflows.map((w) => w.delivery)).toEqual(["now", "silent", "now"]);
  });

  it("cancel leaves the schedule and every workflow as they were", async () => {
    renderSettings();
    await chooseOff();
    const modal = await dialog();

    fireEvent.click(
      within(modal).getByRole("button", { name: "Set all to Tell me now" }),
    );
    fireEvent.click(within(modal).getByRole("button", { name: "Cancel" }));

    await waitFor(() =>
      expect(screen.queryByRole("dialog", BLOCKED_DIALOG)).toBeNull(),
    );
    expect(putBodies).toHaveLength(1);
    expect(schedule.daily.enabled).toBe(true);
    expect(workflows.map((w) => w.delivery)).toEqual(["brief", "brief", "now"]);
    expect(((await dailySwitch()) as HTMLInputElement).checked).toBe(true);
  });

  it("turns briefs off at once when no workflow delivers to the brief", async () => {
    workflows = workflows.filter((w) => w.delivery !== "brief");
    renderSettings();

    await chooseOff();

    await waitFor(() => expect(bothOff(schedule)).toBe(true));
    expect(screen.queryByRole("dialog", BLOCKED_DIALOG)).toBeNull();
  });
});
