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
import { ASK_OR_CHANGE } from "@/features/tasks/constants";
import { waysFor } from "@/features/tasks/dev/flows/ways";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { NO_WHEN } from "@/features/tasks/model/whenModel";
import { useAskEditsStore } from "@/features/tasks/stores/askEditsStore";

const { api, toast } = vi.hoisted(() => ({
  api: { answerAsk: vi.fn(), rewrite: vi.fn() },
  toast: { error: vi.fn(), success: vi.fn() },
}));
vi.mock("@/features/tasks/api/tasksApi", () => ({ tasksApi: api }));
vi.mock("@/lib/toast", () => ({ toast }));
vi.mock("@/features/tasks/hooks/useTaskChat", () => ({
  useTaskChat: () => vi.fn(),
}));
vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ connectIntegration: vi.fn() }),
}));

const emails = (count: number) =>
  Array.from({ length: count }, (_, at) => ({
    id: `apr_${at + 1}`,
    headline: `Email person ${at + 1}`,
    to: null,
    about: null,
    files: [],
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
      mails: [],
      talk: [],
      files: [],
      actions: emails(count),
    },
  }) as unknown as AskingTask;

/** Opens the card with the ways to answer the API would send with it. */
function open({ ask, ...task }: AskingTask) {
  const onOpenPage = vi.fn();
  const asked = { ...task, ask: { ...ask, ways: waysFor(ask) } };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AskCard task={asked} onOpenPage={onOpenPage} />
    </QueryClientProvider>,
  );
  return onOpenPage;
}

const press = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const answered = (approval_ids: string[], answer: "yes" | "no") =>
  waitFor(() =>
    expect(api.answerAsk).toHaveBeenCalledExactlyOnceWith("t1", {
      approval_ids,
      answer,
      ...(answer === "yes" && approval_ids.length > 1 && { words_for: {} }),
    }),
  );

afterEach(cleanup);

beforeEach(() => {
  useAskEditsStore.setState({ byAsk: {} });
  vi.clearAllMocks();
  api.answerAsk.mockResolvedValue({});
});

describe("several actions under one ask", () => {
  it("says yes to the ticked ones alone", async () => {
    open(asking(3));
    fireEvent.click(screen.getByRole("checkbox", { name: "Email person 2" }));
    press("Yes to 2");
    await answered(["apr_1", "apr_3"], "yes");
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("says no to all of them at once", async () => {
    open(asking(3));
    press("No to all 3");
    await answered(["apr_1", "apr_2", "apr_3"], "no");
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

  it("takes a change even to one whose line says it all", () => {
    const task = asking(2);
    task.ask.actions[0].details = [];
    open(task);
    press("Email person 1");
    expect(
      screen.getByRole("textbox", { name: "Ask or change something" }),
    ).toBeTruthy();
  });

  it("makes a change to one of several messages in the others too, and sends them all changed", async () => {
    const task = asking(3);
    task.ask.actions.forEach((action, at) => {
      action.to = `${at + 1}@x.example`;
      action.details = [
        {
          label: "Message",
          value: "",
          expandable: true,
          written: `Hi ${at + 1}, one two three four five.`,
        },
      ];
    });
    api.rewrite.mockImplementation((_id: string, { text }: { text: string }) =>
      Promise.resolve({ text: `${text} Thanks!` }),
    );
    open(task);
    press(/^1@x\.example/);
    fireEvent.change(screen.getByRole("textbox", { name: ASK_OR_CHANGE }), {
      target: { value: "say thanks" },
    });
    press("Send");
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Change the other 2 the same way",
      }),
    );
    await waitFor(() => expect(screen.getAllByText("Changed")).toHaveLength(3));
    press("Send all 3");
    await waitFor(() =>
      expect(api.answerAsk).toHaveBeenCalledExactlyOnceWith("t1", {
        approval_ids: ["apr_1", "apr_2", "apr_3"],
        answer: "yes",
        words_for: Object.fromEntries(
          [1, 2, 3].map((at) => [
            `apr_${at}`,
            `Hi ${at}, one two three four five. Thanks!`,
          ]),
        ),
      }),
    );
  });
});

it("answers a lone action by itself, with what it does in sight", async () => {
  open(asking(1));
  expect(screen.getByText("Words for 1")).toBeTruthy();
  expect(screen.queryByRole("checkbox")).toBeNull();
  press("Yes");
  await answered(["apr_1"], "yes");
});

it("sends a lone message in your words, and keeps them while you look elsewhere", async () => {
  const task = asking(1);
  task.ask.actions[0].details = [
    { label: "Message", value: "", expandable: true, written: "Hi all." },
  ];
  open(task);
  press("Edit");
  fireEvent.change(screen.getByRole("textbox", { name: "The text" }), {
    target: { value: "Hi team." },
  });
  cleanup();
  open(task);
  press("Yes");
  await waitFor(() =>
    expect(api.answerAsk).toHaveBeenCalledExactlyOnceWith("t1", {
      approval_ids: ["apr_1"],
      answer: "yes",
      words: "Hi team.",
    }),
  );
});

it("sends you to the settings for what no button on the card can put right", () => {
  const task = asking(0);
  task.ask.kind = "broken_link";
  const onOpenPage = open(task);
  expect(screen.queryByRole("button", { name: "Full page" })).toBeNull();
  press("Choose when it starts");
  expect(onOpenPage).toHaveBeenCalledOnce();
});
