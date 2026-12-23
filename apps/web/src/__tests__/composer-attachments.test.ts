// @vitest-environment jsdom
/**
 * The composer's message attachments used to live in standalone persisted
 * stores. A calendar event is now a composerStore slice; what the old stores
 * held is dropped, never imported.
 */
import { beforeEach, describe, expect, it } from "vitest";

import { useComposerStore } from "@/stores/composerStore";
import type { SelectedCalendarEventData } from "@/stores/composerStore.types";

const EVENT: SelectedCalendarEventData = {
  id: "evt_1",
  summary: "Standup",
  description: "",
  start: { dateTime: "2026-09-07T09:00:00Z" },
  end: { dateTime: "2026-09-07T09:15:00Z" },
};

const store = () => useComposerStore.getState();

describe("composerStore selections", () => {
  beforeEach(() => {
    store().clearSelectedCalendarEvent();
  });

  it("selects and clears a calendar event", () => {
    store().selectCalendarEvent(EVENT);
    expect(store().selectedCalendarEvent).toEqual(EVENT);

    store().clearSelectedCalendarEvent();
    expect(store().selectedCalendarEvent).toBeNull();
  });
});

describe("composer-storage legacy selection keys", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("removes the legacy selection keys without restoring what they held", async () => {
    // A selection that outlives the session can auto-send something the user
    // never meant to, so the old stores' contents are dropped, not imported.
    localStorage.setItem(
      "workflow-selection-storage",
      JSON.stringify({
        state: { selectedWorkflow: { id: "wf_1" }, autoSend: true },
      }),
    );
    localStorage.setItem(
      "calendar-event-selection-storage",
      JSON.stringify({ state: { selectedCalendarEvent: EVENT } }),
    );
    localStorage.setItem(
      "composer-storage",
      JSON.stringify({ state: { inputText: "draft" }, version: 0 }),
    );

    await useComposerStore.persist.rehydrate();

    expect(store().inputText).toBe("draft");
    expect(store()).not.toHaveProperty("selectedWorkflow");
    expect(store().selectedCalendarEvent).toBeNull();
    expect(localStorage.getItem("workflow-selection-storage")).toBeNull();
    expect(localStorage.getItem("calendar-event-selection-storage")).toBeNull();
  });

  it("is a no-op once the legacy keys are gone", async () => {
    store().selectCalendarEvent(EVENT);

    await useComposerStore.persist.rehydrate();

    expect(store().selectedCalendarEvent).toEqual(EVENT);
  });
});
