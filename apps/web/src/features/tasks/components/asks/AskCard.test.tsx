// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AskCard } from "@/features/tasks/components/asks/AskCard";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { NO_WHEN } from "@/features/tasks/model/whenModel";

const { api, toast } = vi.hoisted(() => ({
  api: { decide: vi.fn(), decideMany: vi.fn(), markRead: vi.fn() },
  toast: { error: vi.fn(), success: vi.fn() },
}));
vi.mock("@/features/tasks/api/tasksApi", () => ({ tasksApi: api }));
vi.mock("@/lib/toast", () => ({ toast }));
vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ connectIntegration: vi.fn() }),
}));

const emails = (count: number) =>
  Array.from({ length: count }, (_, at) => ({
    id: `apr_${at + 1}`,
    headline: `Email person ${at + 1}`,
    details: [{ label: "Message", value: `Words for ${at + 1}` }],
  }));

const asking = (count: number) =>
  ({
    id: "t1",
    when: NO_WHEN,
    others: [],
    apps: [],
    ask: {
      kind: "approval",
      group: "decide",
      id: "apr_1",
      prompt: "Check them?",
      happened: null,
      facts: [],
      choices: [],
      actions: emails(count),
    },
  }) as unknown as AskingTask;

function open(task: AskingTask) {
  const onOpenPage = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AskCard task={task} onOpenPage={onOpenPage} />
    </QueryClientProvider>,
  );
  return onOpenPage;
}

const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const allTaken = (ids: string[]) =>
  Promise.resolve({
    outcomes: ids.map((id) => ({ approval_id: id, resolved: true })),
  });

afterEach(cleanup);

beforeEach(() => {
  vi.clearAllMocks();
  api.decideMany.mockImplementation(allTaken);
  api.decide.mockResolvedValue({});
});

describe("several actions under one ask", () => {
  it("says yes to the ticked ones alone", async () => {
    open(asking(3));
    fireEvent.click(screen.getByRole("checkbox", { name: "Email person 2" }));
    press("Yes to 2");
    await waitFor(() =>
      expect(api.decideMany).toHaveBeenCalledWith(
        ["apr_1", "apr_3"],
        "approve",
      ),
    );
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("says no to all of them at once", async () => {
    open(asking(3));
    press("No to all 3");
    await waitFor(() =>
      expect(api.decideMany).toHaveBeenCalledWith(
        ["apr_1", "apr_2", "apr_3"],
        "deny",
      ),
    );
  });

  it("offers no answer once nothing is ticked", () => {
    open(asking(2));
    for (const box of screen.getAllByRole("checkbox")) fireEvent.click(box);
    expect(screen.queryByRole("button", { name: /^(Yes|No) to/ })).toBeNull();
  });

  it("shows what one says when it is opened", () => {
    open(asking(2));
    expect(screen.queryByText("Words for 2")).toBeNull();
    press("Email person 2");
    expect(screen.getByText("Words for 2")).toBeTruthy();
    expect(screen.queryByText("Words for 1")).toBeNull();
  });

  it("has nothing to open on one whose line says it all", () => {
    const task = asking(2);
    task.ask.actions[0].details = [];
    open(task);
    expect(screen.queryByRole("button", { name: "Email person 1" })).toBeNull();
    expect(screen.getByRole("button", { name: "Email person 2" })).toBeTruthy();
  });

  it("answers more than the server takes at a time in turns", async () => {
    open(asking(35));
    press("Yes to all 35");
    await waitFor(() => expect(api.decideMany).toHaveBeenCalledTimes(2));
    const asked = api.decideMany.mock.calls.map(([ids]) => ids.length);
    expect(asked).toEqual([25, 10]);
  });

  it("says how many did not go through", async () => {
    api.decideMany.mockResolvedValue({
      outcomes: [{ resolved: true }, { resolved: false }],
    });
    open(asking(2));
    press("Yes to all 2");
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith("1 of 2 didn't go through"),
    );
  });
});

it("answers a lone action by itself, with what it does in sight", async () => {
  open(asking(1));
  expect(screen.getByText("Words for 1")).toBeTruthy();
  expect(screen.queryByRole("checkbox")).toBeNull();
  press("Yes");
  await waitFor(() =>
    expect(api.decide).toHaveBeenCalledWith("apr_1", "approve"),
  );
  expect(api.decideMany).not.toHaveBeenCalled();
});

it("sends you to the settings for what no button on the card can put right", () => {
  const task = asking(0);
  task.ask.kind = "blind";
  const onOpenPage = open(task);
  expect(screen.queryByRole("button", { name: "Full page" })).toBeNull();
  press("Fix it");
  expect(onOpenPage).toHaveBeenCalledOnce();
});
