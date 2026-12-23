// @vitest-environment jsdom
/** Editing a task by hand: a stand-in server keeps the task, answers slowly, and may refuse. Whatever the page and the server disagree on at the end is a bug. */
import type { ChecklistItem, TaskDetailResponse } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/features/tasks/api/tasksApi", () => ({
  tasksApi: {
    update: (id: string, fields: Partial<TaskDetailResponse>) =>
      server.change({ ...fields }, `update ${id}`),
    addChecklistItem: (_: string, title: string) =>
      server.change({
        checklist: [
          ...server.task.checklist,
          { id: `s${++server.made}`, title, completed: false },
        ],
      }),
    editChecklistItem: (
      _: string,
      id: string,
      edit: { title?: string; completed?: boolean; position?: number },
    ) => server.editLine(id, edit),
    removeChecklistItem: (_: string, id: string) =>
      server.change({
        checklist: server.task.checklist.filter((line) => line.id !== id),
      }),
  },
}));

import { taskKeys } from "@/features/tasks/api/queryKeys";
import { useTaskEdits } from "@/features/tasks/hooks/useTaskEdits";
import { toTask } from "@/features/tasks/model/toTask";

import { STORED_TASK } from "../../../__tests__/helpers/storedTask";

const STORED: TaskDetailResponse = {
  ...STORED_TASK,
  id: "t1",
  title: "Pack",
  assignee: "user",
  state: "open",
};

const SLOW_MS = 300;
const PAUSE_MS = 600;

const server = {
  task: STORED,
  made: 0,
  refuses: false,
  calls: [] as string[],
  /** How long the next answers take; SLOW_MS once these are used up. */
  delays: [] as number[],
  async change(
    fields: Partial<TaskDetailResponse>,
    name = "checklist",
  ): Promise<TaskDetailResponse> {
    this.calls.push(name);
    const delay = this.delays.shift() ?? SLOW_MS;
    await new Promise((done) => setTimeout(done, delay));
    if (this.refuses) throw new Error("refused");
    this.task = { ...this.task, ...fields };
    return this.task;
  },
  editLine(
    id: string,
    { position, ...edit }: Partial<ChecklistItem> & { position?: number },
  ) {
    const line = this.task.checklist.find((each) => each.id === id);
    if (!line) throw new Error(`no line ${id}`);
    const said = Object.fromEntries(
      Object.entries(edit).filter(([, value]) => value !== undefined),
    );
    const rest = this.task.checklist.filter((each) => each.id !== id);
    const at = position ?? this.task.checklist.indexOf(line);
    return this.change({
      checklist: [
        ...rest.slice(0, at),
        { ...line, ...said },
        ...rest.slice(at),
      ],
    });
  },
};

let client: QueryClient;

function open() {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook(() => useTaskEdits(toTask(server.task)), { wrapper });
  return {
    ...view,
    get task() {
      view.rerender();
      return view.result.current.task;
    },
    edit: (patch: Parameters<typeof view.result.current.update>[0]) =>
      act(() => view.result.current.update(patch)),
  };
}

const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const line = (id: string, title: string, completed = false) => ({
  id,
  title,
  completed,
});
const titles = (task: { checklist: { title: string }[] }) =>
  task.checklist.map(({ title }) => title);

beforeEach(() => {
  vi.useFakeTimers();
  client = new QueryClient();
  client.setQueryData(taskKeys.detail("t1"), STORED);
  Object.assign(server, {
    task: STORED,
    made: 0,
    refuses: false,
    calls: [],
    delays: [],
  });
});
afterEach(() => vi.useRealTimers());

describe("useTaskEdits", () => {
  it("saves a name once, after the typing stops", async () => {
    const page = open();
    for (const title of ["Pack f", "Pack for", "Pack for Goa"]) {
      page.edit({ title });
      await wait(PAUSE_MS / 2);
    }
    expect(page.task.title).toBe("Pack for Goa");
    await wait(PAUSE_MS + SLOW_MS);

    expect(server.calls).toHaveLength(1);
    expect(server.task.title).toBe("Pack for Goa");
  });

  it("keeps what is typed while the last save is still on its way", async () => {
    const page = open();
    page.edit({ title: "Pack for Goa" });
    await wait(PAUSE_MS + SLOW_MS / 2);
    page.edit({ title: "Pack for Goa on Friday" });
    await wait(SLOW_MS);
    expect(page.task.title).toBe("Pack for Goa on Friday");

    await wait(PAUSE_MS + SLOW_MS);
    expect(server.task.title).toBe("Pack for Goa on Friday");
  });

  it("saves edits in the order they were made, however slow the first is", async () => {
    const page = open();
    server.delays = [5 * SLOW_MS, 1, 1];
    page.edit({ priority: "high" });
    page.edit({ priority: "low" });
    page.edit({ priority: "medium" });
    await wait(8 * SLOW_MS);

    expect(server.task.priority).toBe("medium");
    expect(page.task.priority).toBe("medium");
  });

  it("goes back to what was saved when the server refuses", async () => {
    const page = open();
    server.refuses = true;
    page.edit({ priority: "high" });
    expect(page.task.priority).toBe("high");
    await wait(2 * SLOW_MS);

    expect(page.task.priority).toBe("none");
  });

  it("saves the last words when the panel closes before the pause", async () => {
    const page = open();
    page.edit({ title: "Pack light" });
    page.unmount();
    await wait(2 * SLOW_MS);

    expect(server.task.title).toBe("Pack light");
  });

  it("types a list line by line without swapping or doubling a line", async () => {
    const page = open();
    page.edit({ checklist: [line("p1", "Pass")] });
    await wait(PAUSE_MS + SLOW_MS / 2);
    // The first line is being made on the server as it is finished and the next one started.
    page.edit({ checklist: [line("p1", "Passport"), line("p2", "")] });
    await wait(SLOW_MS);
    expect(page.task.checklist.map(({ id }) => id)).toEqual(["p1", "p2"]);
    page.edit({ checklist: [line("p1", "Passport"), line("p2", "Charger")] });
    await wait(PAUSE_MS + 4 * SLOW_MS);

    expect(titles(server.task)).toEqual(["Passport", "Charger"]);
    expect(page.task.checklist.map(({ id }) => id)).toEqual(["p1", "p2"]);
  });

  it("puts a line typed in the middle in the middle, and ticks the right one", async () => {
    server.task = {
      ...STORED,
      checklist: [line("a", "Shoes"), line("b", "Hat")],
    };
    client.setQueryData(taskKeys.detail("t1"), server.task);
    const page = open();
    page.edit({
      checklist: [
        line("a", "Shoes"),
        line("p1", "Socks", true),
        line("b", "Hat"),
      ],
    });
    await wait(PAUSE_MS + 3 * SLOW_MS);

    expect(
      server.task.checklist.map(({ title, completed }) => [title, completed]),
    ).toEqual([
      ["Shoes", false],
      ["Socks", true],
      ["Hat", false],
    ]);
  });

  it("never saves a line nobody wrote in, and removes one cleared away", async () => {
    server.task = { ...STORED, checklist: [line("a", "Shoes")] };
    client.setQueryData(taskKeys.detail("t1"), server.task);
    const page = open();
    page.edit({ checklist: [line("p1", "   ")] });
    await wait(PAUSE_MS + 2 * SLOW_MS);

    expect(server.task.checklist).toEqual([]);
  });
});
