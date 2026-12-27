// @vitest-environment jsdom
/** A task's chat, with a stand-in server that keeps the task: the card GAIA asks with, before and after an answer. */
import type {
  LinkAnswerRequest,
  TaskAskResponse,
  TaskDetailResponse,
} from "@shared/api/generated";
import { DISPLAY_STATE } from "@shared/conversation";
import {
  insertFrame,
  noticeItem,
  stateFrame,
  wokeItem,
} from "@shared/conversation/testing";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { server, toast } = vi.hoisted(() => ({
  server: { task: {} as TaskDetailResponse },
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}));
vi.mock("@/lib/toast", () => ({ toast }));
vi.mock("@/features/tasks/api/tasksApi", () => ({
  tasksApi: {
    get: async () => server.task,
    answerAsk: async (_: string, { answer }: LinkAnswerRequest) => {
      server.task =
        answer === "undo"
          ? ASKING
          : { ...ASKING, ask: null, needs: null, state: "running" };
      return server.task;
    },
  },
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "c1" }),
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/i18n/navigation", () => ({
  Link: ({ children }: { children: ReactNode }) => <span>{children}</span>,
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ connectIntegration: vi.fn() }),
}));
vi.mock("@/components/ui/message-scroller", () => ({
  MessageScrollerItem: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => ({ picture: "" }),
}));

import ChatRenderer from "@/features/chat/components/interface/ChatRenderer";
import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import { waysFor } from "@/features/tasks/dev/flows/ways";
import { useGivenAnswersStore } from "@/features/tasks/stores/givenAnswersStore";
import type { IConversation } from "@/lib/db/chatDb";
import { useChatStore } from "@/stores/chatStore";

import { renderWithQueryClient } from "../../../../__tests__/helpers/queryClient";
import { STORED_TASK } from "../../../../__tests__/helpers/storedTask";

const ASK = {
  kind: "question",
  group: "decide",
  id: "q1",
  happened: null,
  prompt: "Which flowers?",
  mails: [],
  files: [],
  choices: ["Roses", "Tulips"],
  actions: [],
  facts: [],
  options: [],
  story: [],
  talk: [],
} as unknown as TaskAskResponse;
const ASKING = {
  ...STORED_TASK,
  id: "t1",
  title: "Flowers",
  state: "waiting",
  needs: "question",
  ask: { ...ASK, ways: waysFor(ASK) },
} as unknown as TaskDetailResponse;

const feed = (...frames: ReturnType<typeof insertFrame>[]) =>
  act(async () => {
    useLiveConversationStore.getState().applyFrames("c1", frames);
  });

beforeEach(async () => {
  server.task = ASKING;
  sessionStorage.clear();
  useGivenAnswersStore.setState({ byTask: {} });
  useLiveConversationStore.setState({ conversations: {} });
  const now = new Date();
  useChatStore.setState({
    activeConversationId: "c1",
    optimisticMessage: null,
    conversations: [
      {
        id: "c1",
        title: "Flowers",
        taskId: "t1",
        createdAt: now,
        updatedAt: now,
      },
    ] as unknown as IConversation[],
  });
  renderWithQueryClient(<ChatRenderer />);
  await feed(
    insertFrame(wokeItem("todo:r1", 1)),
    insertFrame(noticeItem("asked:r1", 2, "Which flowers? Roses or Tulips?")),
    stateFrame(2, DISPLAY_STATE.IDLE),
  );
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function answerTulips() {
  fireEvent.click(await screen.findByRole("radio", { name: /Tulips/ }));
  fireEvent.click(screen.getByRole("button", { name: "Answer: Tulips" }));
  await screen.findByText("answered “Tulips”");
}

const isPressable = () => screen.queryAllByRole("radio").length > 0;

it("asks once, with the card in place of the message", async () => {
  await screen.findByRole("radio", { name: /Roses/ });
  expect(screen.queryByText(/Roses or Tulips\?/)).toBeNull();
});

it("shows your answer in place of the choices, and keeps it once the chat has it", async () => {
  await answerTulips();
  expect(isPressable()).toBe(false);
  await feed(
    insertFrame(wokeItem("todo:r2", 3, { kind: "answer", answered: "Tulips" })),
  );
  expect(screen.getAllByText(/answered/i)).toHaveLength(1);
  expect(screen.getByText("answered “Tulips”")).toBeTruthy();
});

it("asks again after Undo", async () => {
  await answerTulips();
  const [, { action }] = toast.success.mock.calls[0];
  await act(async () => action.onClick());
  await waitFor(() => expect(isPressable()).toBe(true));
  expect(screen.queryByText(/answered “/)).toBeNull();
});
