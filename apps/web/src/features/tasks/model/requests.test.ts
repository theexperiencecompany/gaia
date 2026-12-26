/** What the page reads from the API and sends back must be the same task: an edit elsewhere never rewrites when it starts. */
import type { TaskResponse, TaskTriggerResponse } from "@shared/api/generated";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { dueOf, fieldsOf, triggerOf } from "@/features/tasks/model/toRequest";
import { toTask } from "@/features/tasks/model/toTask";

import {
  STORED_TASK,
  STORED_TRIGGER,
} from "../../../__tests__/helpers/storedTask";

const withTrigger = (trigger: Partial<TaskTriggerResponse>) =>
  toTask({ ...STORED_TASK, triggers: [{ ...STORED_TRIGGER, ...trigger }] });

const originalTz = process.env.TZ;
beforeEach(() => {
  process.env.TZ = "Asia/Kolkata";
  vi.useFakeTimers({ now: new Date("2027-01-15T06:30:00Z") });
});
afterEach(() => {
  vi.useRealTimers();
  process.env.TZ = originalTz;
});

describe("what starts a task", () => {
  it.each<[string, Partial<TaskTriggerResponse>, Record<string, unknown>]>([
    [
      "a one-time start",
      { kind: "at", run_at: "2027-01-20T03:45:00.000Z" },
      { kind: "at", run_at: "2027-01-20T03:45:00.000Z" },
    ],
    [
      "a repeat, with its zone and how often it may run",
      { cron: "0 8 * * 1-5", timezone: "Europe/London", max_fires: 5 },
      {
        kind: "schedule",
        cron: "0 8 * * 1-5",
        timezone: "Europe/London",
        max_fires: 5,
      },
    ],
    [
      "a repeat that skips weeks, with the week it counts from",
      {
        cron: "0 17 * * 5",
        every_weeks: 2,
        weeks_from: "2027-01-11",
      },
      { cron: "0 17 * * 5", every_weeks: 2, weeks_from: "2027-01-11" },
    ],
    [
      "a repeat's last day",
      { cron: "0 8 * * *", expires_at: "2027-03-31T18:29:59.999Z" },
      { cron: "0 8 * * *", expires_at: "2027-03-31T18:29:59.999Z" },
    ],
    [
      "an event, with everything the page does not show",
      {
        kind: "event",
        trigger_name: "gmail_new_message",
        integration_id: "gmail",
        account_id: "acc_1",
        only_if: "From my landlord",
        config: { label: "INBOX" },
        cooldown_seconds: 60,
      },
      {
        kind: "event",
        trigger_name: "gmail_new_message",
        account_id: "acc_1",
        only_if: "From my landlord",
        config: { label: "INBOX" },
        cooldown_seconds: 60,
        match: "all",
      },
    ],
    [
      "another task finishing",
      { kind: "task", after_task_id: "other" },
      { kind: "task", after_task_id: "other" },
    ],
  ])("%s comes back as it was", (_, stored, sent) => {
    const { when } = withTrigger(stored);
    expect(triggerOf(when, "gaia")).toMatchObject(sent);
  });

  it("keeps your When apart from what GAIA set itself to look at", () => {
    const task = toTask({
      ...STORED_TASK,
      triggers: [
        {
          ...STORED_TRIGGER,
          id: "g",
          kind: "at",
          set_by: "gaia",
          next_fire_at: "2027-01-16T00:00:00Z",
        },
        { ...STORED_TRIGGER, id: "u", cron: "0 8 * * *" },
      ],
    });
    expect(task.when.triggerId).toBe("u");
    expect(task.others).toEqual([]);
    expect(task.nextCheck).toBe("2027-01-16T00:00:00Z");
  });
});

describe("a due date", () => {
  const due = (fields: Partial<TaskResponse>) =>
    toTask({ ...STORED_TASK, assignee: "user", state: "open", ...fields });

  it("stays its own day and clock time wherever it is read", () => {
    process.env.TZ = "America/Los_Angeles";
    const { when } = due({ due_on: "2027-01-20", due_time: "09:05:00" });
    expect(dueOf(when, "you")).toEqual({ on: "2027-01-20", time: "09:05" });
  });

  it("is overdue from its minute, not from its day, and never once it is done", () => {
    const today = {
      due_on: "2027-01-15",
      due_time: "11:59:00",
      due_at: "2027-01-15T06:29:00Z",
    };
    expect(due(today).when.overdue).toBe(true);
    expect(
      due({ ...today, due_time: "12:01:00", due_at: "2027-01-15T06:31:00Z" })
        .when.overdue,
    ).toBe(false);
    expect(due({ ...today, state: "done" }).when.overdue).toBe(false);
  });

  it.each([
    [0, true],
    [1, false],
  ])("a one-time start that happened %i times is late: %s", (fires, isLate) => {
    const past = {
      ...STORED_TRIGGER,
      kind: "at" as const,
      run_at: "2027-01-15T06:00:00Z",
      fire_count: fires,
    };
    const task = due({ assignee: "gaia", state: "waiting", triggers: [past] });
    expect(task.when.overdue).toBe(isLate);
  });

  it("is a start when the task is GAIA's, at nine unless a time is given", () => {
    const when = { ...due({ due_on: "2027-01-20" }).when };
    expect(dueOf(when, "gaia")).toBeNull();
    expect(triggerOf(when, "gaia")).toEqual({
      kind: "at",
      run_at: "2027-01-20T03:30:00.000Z",
    });
  });
});

describe("an edit", () => {
  it("sends only what changed", () => {
    expect(fieldsOf({ priority: "high" })).toEqual({ priority: "high" });
    expect(fieldsOf({ isReminder: true, body: "  " })).toEqual({
      is_reminder: true,
      body: null,
    });
    expect(fieldsOf({ channel: undefined })).toEqual({
      delivery_channel: null,
    });
  });

  it("never saves an empty name", () => {
    expect(fieldsOf({ title: "   ", priority: "low" })).toEqual({
      priority: "low",
    });
  });

  it("leaves where a resumed task stands to the server", () => {
    expect(fieldsOf({ state: "running" })).toEqual({ is_paused: false });
    expect(fieldsOf({ state: "paused" })).toEqual({ is_paused: true });
    expect(fieldsOf({ state: "open" })).toEqual({ is_done: false });
  });
});
