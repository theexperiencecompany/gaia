// @vitest-environment jsdom
/** A refused calendar selection rolls back, but never over a later one the server took. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { server } = vi.hoisted(() => ({
  server: { stored: ["work"], refuse: [] as string[][], unreadable: false },
}));
vi.mock("@/features/calendar/api/calendarApi", () => ({
  calendarApi: {
    fetchCalendarPreferences: async () => {
      if (server.unreadable) throw new Error("unavailable");
      return server.stored;
    },
    updateCalendarPreferences: async (selected: string[]) => {
      await new Promise((resolve) => setTimeout(resolve, 5));
      if (server.refuse.includes(selected)) throw new Error("unavailable");
      server.stored = selected;
    },
  },
}));

import {
  useCalendarPreferences,
  useUpdateCalendarPreferences,
} from "@/features/calendar/hooks/useCalendarPreferences";

async function renderSelection() {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(
    () => ({
      shown: useCalendarPreferences().data,
      save: useUpdateCalendarPreferences().mutate,
    }),
    { wrapper },
  );
  await waitFor(() => expect(result.current.shown).toEqual(["work"]));
  const settled = () =>
    // A failed read is retried once, after a second.
    waitFor(
      () => {
        expect(client.isMutating()).toBe(0);
        expect(client.isFetching()).toBe(0);
      },
      { timeout: 4000 },
    );
  return { result, settled };
}

describe("saving the calendar selection", () => {
  beforeEach(() => {
    server.stored = ["work"];
    server.refuse = [];
    server.unreadable = false;
  });

  it("goes back to the last selection when the server cannot be read either", async () => {
    const { result, settled } = await renderSelection();
    const next = ["work", "home"];
    server.refuse = [next];
    server.unreadable = true;

    act(() => result.current.save(next));
    await settled();

    expect(result.current.shown).toEqual(["work"]);
  });

  it.each([
    ["the first is refused", [true, false], ["work", "home", "family"]],
    ["the second is refused", [false, true], ["work", "home"]],
    ["both are refused", [true, true], ["work"]],
  ])("shows what the server kept when %s", async (_name, refused, kept) => {
    const first = ["work", "home"];
    const second = ["work", "home", "family"];
    server.refuse = [first, second].filter((_, at) => refused[at]);
    const { result, settled } = await renderSelection();

    act(() => {
      result.current.save(first);
      result.current.save(second);
    });
    await settled();

    expect(server.stored).toEqual(kept);
    await waitFor(() => expect(result.current.shown).toEqual(kept));
  });
});
