// @vitest-environment jsdom
import type {
  BriefingScheduleState,
  BriefingScheduleUpdate,
  DailyBriefSettings,
  WeeklyBriefSettings,
} from "@shared/api/generated";
import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { platformLinks } from "@/__tests__/helpers/platformLinks";
import {
  renderWithQueryClient,
  testQueryClient,
} from "@/__tests__/helpers/queryClient";
import { BriefingScheduleSettings } from "@/features/settings/components/BriefingScheduleSettings";
import { useBriefingScheduleSettings } from "@/features/settings/hooks/useBriefingScheduleSettings";
import { toast } from "@/lib/toast";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

vi.mock("@/i18n/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/features/pricing/hooks/useIsPaid", () => ({
  useIsPaid: () => ({
    isPaid: false,
    isUnknown: false,
    hasEverSubscribed: false,
  }),
}));

vi.mock("@/lib/toast", () => ({
  toast: { error: vi.fn(), success: vi.fn() },
}));

const { getSchedule, putSchedule, getLinks, getPriority } = vi.hoisted(() => ({
  getSchedule: vi.fn(),
  putSchedule: vi.fn(),
  getLinks: vi.fn(),
  getPriority: vi.fn(),
}));
const READS: Record<string, () => unknown> = {
  "/api/v1/briefings/schedule": () => getSchedule(),
  "/api/v1/platform-links": () => getLinks(),
  "/api/v1/user/chat-channel-priority": () => getPriority(),
};
vi.mock("@/lib/api/typed", () => ({
  api: {
    get: (path: string) => READS[path](),
    put: (_path: string, init: { body: BriefingScheduleUpdate }) =>
      putSchedule(init.body),
    patch: vi.fn(),
  },
}));

const DAILY: DailyBriefSettings = {
  enabled: true,
  days: "every_day",
  hour: 8,
  channels: ["email", "chat"],
};
const WEEKLY: WeeklyBriefSettings = { enabled: true, channels: ["email"] };

/** The local "HH:MM:SS" the API reports a daily brief lands at: the hour, at the user's slot minute. */
function landsAt(hour: number): string {
  return `${String(hour).padStart(2, "0")}:17:00`;
}

function stored(
  daily: Partial<DailyBriefSettings> = {},
  weekly: Partial<WeeklyBriefSettings> = {},
  runs: Partial<BriefingScheduleState> = {},
): BriefingScheduleState {
  const d = { ...DAILY, ...daily };
  return {
    daily: d,
    weekly: { ...WEEKLY, ...weekly },
    paused_for_plan: false,
    next_daily_brief_at: null,
    has_daily_brief: d.enabled,
    daily_brief_lands_at: d.enabled ? landsAt(d.hour) : null,
    ...runs,
  };
}

function renderSchedule(schedule: BriefingScheduleState) {
  getSchedule.mockResolvedValue(schedule);
  return renderWithQueryClient(<BriefingScheduleSettings />);
}

function echoSaves(base: BriefingScheduleState) {
  putSchedule.mockImplementation((update: BriefingScheduleUpdate) =>
    Promise.resolve({ ...base, daily: update.daily, weekly: update.weekly }),
  );
}

const row = (name: string) =>
  screen.findByRole("group", { name: new RegExp(`^${name}$`) });

beforeEach(() => {
  vi.clearAllMocks();
  getLinks.mockResolvedValue(platformLinks("telegram"));
  getPriority.mockResolvedValue({
    priority: ["telegram"],
    phone_reachable: false,
  });
});

describe("the daily brief and the weekly digest, set apart", () => {
  it("shows days, time and channels for the daily brief, and only channels for the digest", async () => {
    renderSchedule(stored());

    const daily = await row("Daily brief");
    expect(
      within(daily).getByRole("radio", { name: "Every day" }),
    ).toBeTruthy();
    expect(within(daily).getByRole("button", { name: /hour/i })).toBeTruthy();
    const weekly = await row("Weekly digest");
    expect(within(weekly).queryByRole("radio")).toBeNull();
    expect(
      within(weekly)
        .getByRole("button", { name: "Email" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    expect(
      within(weekly)
        .getByRole("button", { name: "Telegram" })
        .getAttribute("aria-pressed"),
    ).toBe("false");
  });

  it("turns the digest off on its own, keeping the daily brief as stored", async () => {
    const base = stored();
    echoSaves(base);
    renderSchedule(base);

    fireEvent.click(
      await screen.findByRole("switch", { name: "Weekly digest" }),
    );

    await waitFor(() =>
      expect(putSchedule).toHaveBeenCalledWith({
        daily: DAILY,
        weekly: { enabled: false, channels: ["email"] },
      }),
    );
  });

  it("saves weekdays for the daily brief", async () => {
    const base = stored();
    echoSaves(base);
    renderSchedule(base);

    fireEvent.click(
      within(await row("Daily brief")).getByRole("radio", {
        name: "Weekdays",
      }),
    );

    await waitFor(() =>
      expect(putSchedule).toHaveBeenCalledWith({
        daily: { ...DAILY, days: "weekdays" },
        weekly: WEEKLY,
      }),
    );
  });

  it("sends the digest to chat too when its chat chip is pressed", async () => {
    const base = stored();
    echoSaves(base);
    renderSchedule(base);

    fireEvent.click(
      within(await row("Weekly digest")).getByRole("button", {
        name: "Telegram",
      }),
    );

    await waitFor(() =>
      expect(putSchedule).toHaveBeenCalledWith({
        daily: DAILY,
        weekly: { enabled: true, channels: ["email", "chat"] },
      }),
    );
  });

  it("hides the daily brief's days and time while it is off", async () => {
    renderSchedule(stored({ enabled: false }));

    const daily = await row("Daily brief");
    expect(within(daily).queryByRole("radio")).toBeNull();
    expect(within(daily).queryByRole("button", { name: "Email" })).toBeNull();
  });

  it("offers to link a chat app when none is linked", async () => {
    getLinks.mockResolvedValue(platformLinks());
    getPriority.mockResolvedValue({ priority: [], phone_reachable: false });
    renderSchedule(stored());

    const weekly = await row("Weekly digest");
    expect(
      await within(weekly).findByRole("link", { name: "Link a chat app" }),
    ).toBeTruthy();
    expect(
      within(weekly).queryByRole("button", { name: "Telegram" }),
    ).toBeNull();
  });
});

const QUIET_NOTE = "Lands at 8:17 AM, when your quiet hours end.";

describe("the daily brief hour quiet hours hold it to", () => {
  it("says the brief lands when quiet hours end for an hour inside them", async () => {
    renderSchedule(
      stored({ hour: 6 }, {}, { daily_brief_lands_at: landsAt(8) }),
    );

    expect(await screen.findByText(QUIET_NOTE)).toBeTruthy();
  });

  it("stays quiet for the hour quiet hours end", async () => {
    renderSchedule(stored({ hour: 8 }));

    await screen.findAllByText("8 AM");
    expect(screen.queryByText(QUIET_NOTE)).toBeNull();
  });
});

describe("a schedule that does not run without Pro", () => {
  beforeEach(() => {
    useUpgradeModalStore.getState().closeModal({ force: true });
  });

  it("says the briefs are paused and offers the upgrade", async () => {
    renderSchedule(stored({}, {}, { paused_for_plan: true }));

    expect(await screen.findByText("Your briefs are paused")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Subscribe" }));

    const modal = useUpgradeModalStore.getState();
    expect([modal.open, modal.source, modal.dismissible]).toEqual([
      true,
      "settings_briefings",
      true,
    ]);
  });

  it("says nothing of the plan when the briefs run", async () => {
    renderSchedule(stored());

    await screen.findAllByText("8 AM");
    expect(screen.queryByText("Your briefs are paused")).toBeNull();
  });
});

describe("when the next daily brief lands", () => {
  it("names the day and hour of the next one, on the reader's clock", async () => {
    const next = new Date(2026, 10, 16, 9, 0).toISOString();
    renderSchedule(stored({ hour: 9 }, {}, { next_daily_brief_at: next }));

    expect(
      await screen.findByText("Next one Mon, Nov 16, 9:00 AM."),
    ).toBeTruthy();
  });
});

describe("saving the schedule", () => {
  const BASE = stored();

  async function loaded() {
    const client = testQueryClient();
    const hook = renderHook(() => useBriefingScheduleSettings(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });
    await waitFor(() => expect(hook.result.current.schedule).not.toBeNull());
    return hook;
  }

  beforeEach(() => {
    getSchedule.mockResolvedValue(BASE);
    echoSaves(BASE);
  });

  it("saves a new hour with the rest of both briefs as stored", async () => {
    const { result } = await loaded();

    act(() => result.current.update({ daily: { hour: 7 } }));

    await waitFor(() =>
      expect(putSchedule).toHaveBeenCalledWith({
        daily: { ...DAILY, hour: 7 },
        weekly: WEEKLY,
      }),
    );
    await waitFor(() => expect(result.current.schedule?.daily.hour).toBe(7));
  });

  it("does not call the server when nothing changed", async () => {
    const { result } = await loaded();

    act(() => result.current.update({ daily: { hour: 8 } }));

    expect(putSchedule).not.toHaveBeenCalled();
  });

  it("rolls back a change the server refused", async () => {
    putSchedule.mockRejectedValue(new Error("500"));
    const { result } = await loaded();

    act(() => result.current.update({ weekly: { enabled: false } }));

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(result.current.schedule).toEqual(BASE);
  });

  it("offers a retry when the schedule could not be read", async () => {
    getSchedule
      .mockRejectedValueOnce(new Error("network down"))
      .mockResolvedValue(BASE);
    renderWithQueryClient(<BriefingScheduleSettings />);

    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));

    expect((await screen.findAllByText("8 AM")).length).toBeGreaterThan(0);
  });
});
