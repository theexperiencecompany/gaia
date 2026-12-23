// @vitest-environment jsdom
/** What the event sidebar sends when an event is edited, and what the answer may overwrite. */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { updateEventByAgent, createEventDefault } = vi.hoisted(() => ({
  updateEventByAgent: vi.fn(),
  createEventDefault: vi.fn(),
}));
vi.mock("@/features/calendar/api/calendarApi", () => ({
  calendarApi: { updateEventByAgent, createEventDefault },
}));
vi.mock("@/lib/toast", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { useEventSidebar } from "@/features/calendar/hooks/useEventSidebar";
import type { GoogleCalendarEvent } from "@/types/features/calendarTypes";

const TIMED = {
  id: "e1",
  summary: "Standup",
  start: { dateTime: "2026-12-20T10:00:00Z", timeZone: "UTC" },
  end: { dateTime: "2026-12-20T11:00:00Z", timeZone: "UTC" },
} as GoogleCalendarEvent;
const ALL_DAY = {
  id: "e2",
  summary: "Offsite",
  start: { date: "2026-12-20" },
  end: { date: "2026-12-21" },
} as GoogleCalendarEvent;

function openSidebar(event: GoogleCalendarEvent) {
  const { result } = renderHook(() => useEventSidebar());
  act(() => result.current.openForEvent(event));
  return result;
}

/** Hold the save open until the returned function answers it. */
function holdSave(): (event: GoogleCalendarEvent) => Promise<void> {
  let answer: (event: GoogleCalendarEvent) => void = () => undefined;
  updateEventByAgent.mockReturnValueOnce(
    new Promise<GoogleCalendarEvent>((resolve) => {
      answer = resolve;
    }),
  );
  return (event) => act(async () => answer(event));
}

const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("useEventSidebar", () => {
  const originalTz = process.env.TZ;

  beforeEach(() => {
    vi.useFakeTimers();
    updateEventByAgent.mockReset();
    process.env.TZ = "UTC";
  });
  afterEach(() => {
    vi.useRealTimers();
    process.env.TZ = originalTz;
  });

  it("saves both ends when the start and then the end change within a second", async () => {
    updateEventByAgent.mockResolvedValue(TIMED);
    const sidebar = openSidebar(TIMED);

    act(() => sidebar.current.handleDateChange("start", "2026-12-20T12:00"));
    await pass(500);
    act(() => sidebar.current.handleDateChange("end", "2026-12-20T13:00"));
    await pass(1000);

    expect(updateEventByAgent).toHaveBeenCalledTimes(1);
    expect(updateEventByAgent).toHaveBeenCalledWith({
      event_id: "e1",
      calendar_id: "primary",
      start: "2026-12-20T12:00:00.000Z",
      end: "2026-12-20T13:00:00.000Z",
      timezone: "UTC",
    });
  });

  it.each(["Asia/Kolkata", "America/New_York"])(
    "keeps an all-day event on the days picked in %s",
    async (timeZone) => {
      process.env.TZ = timeZone;
      updateEventByAgent.mockResolvedValue(ALL_DAY);
      const sidebar = openSidebar(ALL_DAY);
      expect(sidebar.current.startDate).toBe("2026-12-20T00:00");
      expect(sidebar.current.endDate).toBe("2026-12-20T23:59");

      // One pick of the range picker: both ends change before the form renders again.
      act(() => {
        sidebar.current.handleDateChange("start", "2026-12-22T00:00");
        sidebar.current.handleDateChange("end", "2026-12-22T23:59");
      });
      expect(sidebar.current.startDate).toBe("2026-12-22T00:00");
      await pass(1000);

      expect(updateEventByAgent).toHaveBeenCalledWith({
        event_id: "e2",
        calendar_id: "primary",
        start: "2026-12-22",
        end: "2026-12-23",
      });
    },
  );

  it("sends only the end that changed, so the other keeps its seconds", async () => {
    updateEventByAgent.mockResolvedValue(TIMED);
    const sidebar = openSidebar(TIMED);

    act(() => sidebar.current.handleDateChange("start", "2026-12-20T09:00"));
    await pass(1000);

    expect(updateEventByAgent).toHaveBeenCalledWith({
      event_id: "e1",
      calendar_id: "primary",
      start: "2026-12-20T09:00:00.000Z",
      timezone: "UTC",
    });
  });

  it("saves a start that first landed after the end, once the end is moved too", async () => {
    updateEventByAgent.mockResolvedValue(TIMED);
    const sidebar = openSidebar(TIMED);
    act(() => sidebar.current.handleDateChange("start", "2026-12-20T14:00"));
    await pass(1000);
    expect(updateEventByAgent).not.toHaveBeenCalled();

    act(() => sidebar.current.handleDateChange("end", "2026-12-20T15:00"));
    await pass(1000);

    expect(updateEventByAgent).toHaveBeenCalledWith(
      expect.objectContaining({
        start: "2026-12-20T14:00:00.000Z",
        end: "2026-12-20T15:00:00.000Z",
      }),
    );
  });

  it("turns a one-hour event into one whole day", async () => {
    updateEventByAgent.mockResolvedValue(ALL_DAY);
    const sidebar = openSidebar(TIMED);

    await act(async () => sidebar.current.setIsAllDay(true));

    expect(updateEventByAgent).toHaveBeenCalledWith({
      event_id: "e1",
      calendar_id: "primary",
      is_all_day: true,
      start: "2026-12-20",
      end: "2026-12-21",
    });
  });

  it("creates an all-day event through its last day", async () => {
    const { result } = renderHook(() => useEventSidebar());
    act(() => result.current.openForCreate(new Date("2026-12-22T00:00:00Z")));
    act(() => {
      result.current.handleSummaryChange("Trip");
      result.current.setIsAllDay(true);
      result.current.setSelectedCalendarId("primary");
      result.current.handleDateChange("start", "2026-12-22T00:00");
      result.current.handleDateChange("end", "2026-12-23T23:59");
    });

    await act(() => result.current.handleCreate());

    expect(createEventDefault).toHaveBeenCalledWith(
      expect.objectContaining({ start: "2026-12-22", end: "2026-12-24" }),
    );
  });

  it("keeps text typed while an earlier save is on its way", async () => {
    const answer = holdSave();
    const sidebar = openSidebar(TIMED);
    act(() => sidebar.current.handleSummaryChange("Standup A"));
    await pass(800);
    act(() => sidebar.current.handleSummaryChange("Standup AB"));

    await answer({ ...TIMED, summary: "Standup A", description: "Added" });

    expect(sidebar.current.summary).toBe("Standup AB");
    expect(sidebar.current.description).toBe("Added");
  });

  it("does not bring back an event the user has since left", async () => {
    const answer = holdSave();
    const sidebar = openSidebar(TIMED);
    act(() => sidebar.current.handleSummaryChange("Standup A"));
    await pass(800);
    act(() => sidebar.current.openForEvent(ALL_DAY));

    await answer({ ...TIMED, summary: "Standup A" });

    expect(sidebar.current.selectedEvent?.id).toBe("e2");
    expect(sidebar.current.summary).toBe("Offsite");
    expect(sidebar.current.isAllDay).toBe(true);
  });
});
