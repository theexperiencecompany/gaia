// @vitest-environment jsdom
import type { TaskFailure } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { STORED_TASK } from "@/__tests__/helpers/storedTask";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import { useSeenFailure } from "@/features/tasks/hooks/useSeenFailure";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { toTask } from "@/features/tasks/model/toTask";

const { api } = vi.hoisted(() => ({
  api: { run: vi.fn(), markSeen: vi.fn() },
}));
vi.mock("@/features/tasks/api/tasksApi", () => ({ tasksApi: api }));

const FAILURE: TaskFailure = {
  run_id: "r1",
  at: new Date().toISOString(),
  why: "Google Sheets didn't answer.",
  after: "tries_again",
  after_at: new Date().toISOString(),
  may_be_half_done: false,
  is_unseen: true,
};
const broken = (fields: Partial<TaskFailure> = {}): Task =>
  toTask({ ...STORED_TASK, failure: { ...FAILURE, ...fields } });

const inApp = (children: ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>,
  );
const rows = (task: Task) =>
  inApp(<TaskRows tasks={[task]} onToggleDone={vi.fn()} onOpen={vi.fn()} />);

function Opened({ task }: { task: Task }) {
  useSeenFailure(task);
  return null;
}

afterEach(cleanup);
beforeEach(() => {
  vi.clearAllMocks();
  api.run.mockResolvedValue(STORED_TASK);
  api.markSeen.mockResolvedValue(STORED_TASK);
});

it("says in the list why a task did not work, and sets it going again", async () => {
  const task = broken();
  rows(task);
  expect(
    screen.getByText(/^Didn't work at .*Google Sheets didn't answer\.$/),
  ).toBeTruthy();
  fireEvent.click(
    screen.getByRole("button", { name: `Try ${task.title} again` }),
  );
  await waitFor(() => expect(api.run).toHaveBeenCalledWith(task.id));
});

it("is a row like any other once it was seen and goes on by itself", () => {
  rows(broken({ is_unseen: false }));
  expect(screen.queryByText(/Didn't work/)).toBeNull();
  cleanup();
  rows(broken({ is_unseen: false, after: "stopped" }));
  expect(screen.getByText(/Didn't work/)).toBeTruthy();
});

it("is seen once its page opens, but not while only you can set it going", async () => {
  inApp(<Opened task={broken({ after: "stopped" })} />);
  const task = broken();
  inApp(<Opened task={task} />);
  await waitFor(() =>
    expect(api.markSeen).toHaveBeenCalledExactlyOnceWith(task.id, "r1"),
  );
});
