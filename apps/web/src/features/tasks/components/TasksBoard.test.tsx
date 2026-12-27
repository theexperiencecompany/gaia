// @vitest-environment jsdom
/** The Tasks page with a stand-in server that keeps its tasks and the live chats they run in. */
import type {
  LastAnswer,
  LinkAnswerRequest,
  TaskAskResponse,
  TaskDetailResponse,
  TaskRunResponse,
  TaskTidyRequest,
  ToolTimeline,
} from "@shared/api/generated";
import {
  type ConversationFrame,
  DISPLAY_STATE,
  type DisplayState,
} from "@shared/conversation";
import {
  insertFrame,
  screenFrame,
  stateFrame,
  updateFrame,
  wokeItem,
  workItem,
} from "@shared/conversation/testing";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { server, socket, toast } = vi.hoisted(() => ({
  server: {
    tasks: [] as TaskDetailResponse[],
    runs: [] as TaskRunResponse[],
    streams: [] as {
      chat: string;
      push: (frame: unknown) => void;
      drop: () => void;
      isOver: () => boolean;
    }[],
    stop: vi.fn(async () => undefined),
    usageBackAt: null as string | null,
    ideas: [] as { id: string; slug: string; title: string }[],
    tidied: [] as TaskTidyRequest[],
  },
  socket: { handlers: new Map<string, () => void>() },
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}));

vi.mock("@/lib/toast", () => ({ toast }));
vi.mock("@/lib/websocket/WebSocketManager", () => ({
  wsManager: {
    on: (type: string, handler: () => void) =>
      socket.handlers.set(type, handler),
    off: vi.fn(),
    onConnect: vi.fn(),
    offConnect: vi.fn(),
  },
}));
vi.mock("@/features/tasks/api/tasksApi", () => ({
  tasksApi: {
    list: async () => ({
      tasks: server.tasks,
      has_more: false,
      usage_back_at: server.usageBackAt,
    }),
    ideas: async () => server.ideas,
    get: async (id: string) => {
      const task = server.tasks.find((each) => each.id === id);
      if (!task) throw new Error("no such task");
      return task;
    },
    runs: async () => ({ runs: server.runs, next_before: null }),
    markSeen: async () => undefined,
    tidy: async (body: TaskTidyRequest) => {
      server.tidied.push(body);
      for (const id of body.task_ids)
        change(id, {
          closes_at: null,
          ...(!body.is_kept && {
            state: "done",
            completed_at: new Date().toISOString(),
          }),
        });
    },
    answerAsk: async (id: string, { answer, words }: LinkAnswerRequest) => {
      change(id, {
        ask: null,
        needs: null,
        state: "running",
        last_answer: {
          about: [id],
          answer,
          words: words ?? null,
          given_in: null,
          at: "2027-01-04T11:00:00Z",
        },
      });
      return server.tasks.find((each) => each.id === id);
    },
  },
}));
vi.mock("@/features/tasks/api/inboxApi", () => ({
  inboxApi: new Proxy({}, { get: () => async () => null }),
}));
vi.mock("@/features/chat/api/chatApi", () => ({
  ConversationNotFoundError: class extends Error {},
  ConversationEventsRefusedError: class extends Error {},
  chatApi: {
    stopConversation: server.stop,
    subscribeToConversationEvents: (
      chat: string,
      onData: (raw: string) => void,
      signal: AbortSignal,
    ) =>
      new Promise<void>((resolve, reject) => {
        signal.addEventListener("abort", () => resolve());
        server.streams.push({
          chat,
          push: (frame) => onData(JSON.stringify({ frame })),
          drop: () => reject(new Error("dropped")),
          isOver: () => signal.aborted,
        });
      }),
  },
}));
vi.mock("@/lib/db/chatDb", () => ({
  db: {
    getConversationLog: async () => undefined,
    putConversationLog: async () => undefined,
    getAllConversations: async () => [],
  },
}));
vi.mock("@/features/tasks/hooks/useSendPlaces", () => ({
  useSendPlaces: () => [],
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({}),
  usePathname: () => "/tasks",
}));
vi.mock("next-intl", () => ({ useLocale: () => "en" }));
vi.mock("@/i18n/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  Link: () => null,
}));
vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ connectIntegration: vi.fn(), integrations: [] }),
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => ({ user_id: "me", picture: "" }),
}));

import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import TasksBoard from "@/features/tasks/components/TasksBoard";
import { waysFor } from "@/features/tasks/dev/flows/ways";
import { useTasksWebSocket } from "@/features/tasks/hooks/useTasksWebSocket";
import { useAskEditsStore } from "@/features/tasks/stores/askEditsStore";
import { useUndoStore } from "@/features/tasks/stores/undoStore";

import { renderWithQueryClient } from "../../../__tests__/helpers/queryClient";
import { STORED_TASK } from "../../../__tests__/helpers/storedTask";

const CHAT = "chat-1";

const task = (id: string, more: Partial<TaskDetailResponse> = {}) => ({
  ...STORED_TASK,
  id,
  title: `Task ${id}`,
  ...more,
});

const change = (id: string, more: Partial<TaskDetailResponse>) => {
  server.tasks = server.tasks.map((each) =>
    each.id === id ? { ...each, ...more } : each,
  );
};

/** What the server pushes after any change of a task. */
const pushed = () => act(async () => socket.handlers.get("tasks.changed")?.());

const changed = async (id: string, more: Partial<TaskDetailResponse>) => {
  change(id, more);
  await pushed();
};

function Page({ id }: { id: string }) {
  useTasksWebSocket();
  return <TasksBoard initialOpenId={id} />;
}
const openPage = (id: string) => renderWithQueryClient(<Page id={id} />);
const openList = () => renderWithQueryClient(<TasksBoard />);

/** The page a row opened; the list stays mounted under it. */
const onPage = () => {
  const page = document.querySelector<HTMLElement>("main:not(.hidden)");
  if (!page) throw new Error("no page is open");
  return within(page);
};
const button = (name: string | RegExp) =>
  onPage().queryByRole("button", { name });
const press = async (name: string | RegExp) => {
  const found = await screen.findByRole("button", { name });
  await act(async () => {
    fireEvent.click(found);
  });
};
/** The ways on are arrows too, which say the same to a screen reader. */
const moveOn = async () =>
  act(async () => {
    fireEvent.click(onPage().getByText("Next"));
  });

beforeEach(() => {
  window.history.replaceState(null, "", "/tasks");
  Element.prototype.animate = vi.fn();
  // Browsers answer with a promise by now, which an effect must not hand back to React.
  Element.prototype.scrollIntoView = vi.fn(() => Promise.resolve());
  server.tasks = [];
  server.runs = [];
  server.streams = [];
  server.usageBackAt = null;
  server.ideas = [];
  server.tidied = [];
  server.stop.mockClear();
  localStorage.clear();
  useLiveConversationStore.setState({ conversations: {} });
  useAskEditsStore.setState({ byAsk: {} });
  useUndoStore.setState({ offered: undefined, bars: 0 });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const call = (id: string, message: string, output: string | null) => ({
  key: id,
  kind: "tool" as const,
  data: {
    tool_name: "search_web",
    tool_category: "search",
    message,
    show_category: false,
    tool_call_id: id,
    output,
  },
});

/** GAIA's work of a run: what it did so far, and what it does now. */
const work = (...calls: [string, string | null][]) => ({
  ...workItem("w1", 2, "running"),
  timeline: {
    steps: calls.map(([message, output], at) =>
      call(`c${at + 1}`, message, output),
    ),
    cards: [],
    progress: {
      message: calls.at(-1)?.[0] ?? "",
      tool_name: "search_web",
      tool_category: "search",
      integration_name: null,
      icon_url: null,
      show_category: false,
    },
  } as unknown as ToolTimeline as never,
});

const stream = () => {
  const live = server.streams.findLast(({ isOver }) => !isOver());
  if (!live) throw new Error("no chat is being followed");
  return live;
};
const live = async (...frames: ConversationFrame[]) => {
  await waitFor(() => stream());
  await act(async () => {
    for (const frame of frames) stream().push(frame);
  });
};
const doing = (display: DisplayState) => stateFrame(2, display);
const BUSY = doing(DISPLAY_STATE.WORKING);

/** What GAIA does now, on the row its steps are behind. */
const theLine = (says: RegExp) => screen.findByRole("button", { name: says });

describe("a task GAIA works on", () => {
  const RUNNING = {
    state: "running",
    run_count: 1,
    conversation_id: CHAT,
  } as const;

  it("says in one line what GAIA does now, and opens to the steps so far", async () => {
    server.tasks = [task("t1", RUNNING)];
    openPage("t1");
    await live(
      screenFrame([
        wokeItem("todo:r1", 1),
        work(["Reading three reviews", "Read"], ["Searching for hotels", null]),
      ]),
      BUSY,
    );

    const line = await theLine(/Searching for hotels/);
    expect(screen.queryByText("GAIA is working on it")).toBeNull();
    expect(line.getAttribute("aria-expanded")).toBe("false");
    expect(server.streams.map(({ chat }) => chat)).toEqual([CHAT]);

    fireEvent.click(line);
    expect(line.getAttribute("aria-expanded")).toBe("true");
    expect(onPage().getByText("Reading three reviews")).toBeTruthy();
  });

  it("shows only what this run did, not the one before it", async () => {
    server.tasks = [task("t1", RUNNING)];
    openPage("t1");
    await live(
      screenFrame([
        wokeItem("todo:r0", 1),
        {
          ...work(["Booking last week's table", "Booked"]),
          id: "work:w0",
          task_id: "w0",
          status: "done",
        },
        wokeItem("todo:r1", 3),
      ]),
      stateFrame(3, DISPLAY_STATE.WORKING),
    );
    await waitFor(() =>
      expect(onPage().getByText("Working on it")).toBeTruthy(),
    );
    expect(button(/Booking/)).toBeNull();
    expect(button(/Used/)).toBeNull();
  });

  it("shows a run that starts while the page is open, once it has its chat", async () => {
    server.tasks = [task("t1", { state: "standing" })];
    openPage("t1");
    expect(await screen.findByText("Starts when you ask")).toBeTruthy();
    expect(server.streams).toEqual([]);

    await changed("t1", { state: "running", run_count: 1 });
    expect(await screen.findByText("GAIA is working on it")).toBeTruthy();
    expect(button("Stop")).toBeNull();

    await changed("t1", { conversation_id: CHAT });
    await live(
      insertFrame(wokeItem("todo:r1", 1)),
      insertFrame(work(["Searching for hotels", null])),
      BUSY,
    );
    expect(await theLine(/Searching for hotels/)).toBeTruthy();
  });

  it("keeps the last line while the connection is away, and goes on when it is back", async () => {
    server.tasks = [task("t1", RUNNING)];
    openPage("t1");
    await live(
      screenFrame([
        wokeItem("todo:r1", 1),
        work(["Searching for hotels", null]),
      ]),
      BUSY,
    );
    await theLine(/Searching for hotels/);

    vi.spyOn(console, "error").mockImplementationOnce(vi.fn());
    await act(async () => stream().drop());
    expect(button(/Searching for hotels/)).toBeTruthy();

    await waitFor(() => expect(server.streams).toHaveLength(2), {
      timeout: 5000,
    });
    await live(
      updateFrame(
        work(["Searching for hotels", "Found"], ["Comparing prices", null]),
        3,
      ),
    );
    expect(await theLine(/Comparing prices/)).toBeTruthy();
  });

  it("gives way to what GAIA asks, and lets the chat go", async () => {
    server.tasks = [task("t1", RUNNING)];
    openPage("t1");
    await live(screenFrame([wokeItem("todo:r1", 1)]), BUSY);
    await changed("t1", {
      state: "waiting",
      needs: "question",
      ask: question({ choices: ["Roses", "Tulips"] }),
    });
    expect(await screen.findByRole("radio", { name: /Tulips/ })).toBeTruthy();
    expect(button("Stop")).toBeNull();
    expect(server.streams.every(({ isOver }) => isOver())).toBe(true);
  });

  it("is what it was for a task that never had a chat", async () => {
    server.tasks = [task("t1", { state: "running", run_count: 1 })];
    openPage("t1");
    expect(await screen.findByText("GAIA is working on it")).toBeTruthy();
    expect(button("Stop")).toBeNull();
    expect(server.streams).toEqual([]);
  });

  it("stops the run, says so until it has, and then says you stopped it", async () => {
    server.tasks = [task("t1", RUNNING)];
    openPage("t1");
    await live(
      screenFrame([
        wokeItem("todo:r1", 1),
        work(["Searching for hotels", null]),
      ]),
      BUSY,
    );
    await press("Stop");
    expect(server.stop).toHaveBeenCalledExactlyOnceWith(CHAT);
    // The chat is quiet at once; the run ends a moment later.
    await live(doing(DISPLAY_STATE.IDLE));
    expect(await screen.findByText("Stopping")).toBeTruthy();
    expect(screen.queryByText("GAIA is working on it")).toBeNull();

    server.runs = [
      {
        id: "r1",
        cause: "manual",
        status: "stopped",
        started_at: "2027-01-04T10:00:00Z",
        calls: [],
      } as unknown as TaskRunResponse,
    ];
    await changed("t1", { state: "on_demand" });
    expect(await screen.findByText("stopped it")).toBeTruthy();
    expect(screen.queryByText("Stopping")).toBeNull();
    expect(screen.getByText("Starts when you ask")).toBeTruthy();
  });

  it("keeps its last line from when the chat is quiet until the run is over", async () => {
    server.tasks = [task("t1", RUNNING)];
    openPage("t1");
    await live(screenFrame([wokeItem("todo:r1", 1), work(["Booking", null])]));
    await live(BUSY);
    await theLine(/Booking/);
    await live(doing(DISPLAY_STATE.IDLE));
    expect(button(/Booking/)).toBeTruthy();
    expect(onPage().queryByText("GAIA is working on it")).toBeNull();

    await changed("t1", { state: "done" });
    expect(await screen.findByText("Finished")).toBeTruthy();
    expect(button(/Booking/)).toBeNull();
  });

  it("goes on showing the run when it could not be stopped", async () => {
    server.tasks = [task("t1", RUNNING)];
    server.stop.mockRejectedValueOnce(new Error("offline"));
    vi.spyOn(console, "error").mockImplementationOnce(vi.fn());
    openPage("t1");
    await live(
      screenFrame([
        wokeItem("todo:r1", 1),
        work(["Searching for hotels", null]),
      ]),
      BUSY,
    );
    await press("Stop");
    await waitFor(() => expect(toast.error).toHaveBeenCalledOnce());
    expect(button(/Searching for hotels/)).toBeTruthy();
    expect(button("Stop")).toBeTruthy();
  });
});

const ASKED_AT = "2027-01-04T10:00:00Z";

function question(more: Partial<TaskAskResponse> = {}): TaskAskResponse {
  const made = {
    kind: "question",
    group: "decide",
    id: "q1",
    asked_at: ASKED_AT,
    asked_back: null,
    happened: null,
    prompt: "Which flowers?",
    because: null,
    mails: [],
    choices: [],
    actions: [],
    facts: [],
    options: [],
    story: [],
    talk: [],
    files: [],
    ...more,
  } as unknown as TaskAskResponse;
  return { ...made, ways: waysFor(made) };
}

const asking = (id: string, ask: TaskAskResponse) =>
  task(id, { state: "waiting", needs: ask.kind, ask });

const answered = (more: Partial<LastAnswer>): LastAnswer => ({
  about: ["q1"],
  answer: "say",
  words: null,
  given_in: null,
  at: "2027-01-04T10:05:00Z",
  ...more,
});

/** Somebody answered it, or it stopped asking, while its page is open. */
const over = (id: string, given: LastAnswer | null) =>
  changed(id, { state: "running", needs: null, ask: null, last_answer: given });

const option = (name: RegExp) =>
  screen.getByRole<HTMLInputElement>("radio", { name });

describe("an ask that is answered somewhere else while its page is open", () => {
  it("keeps the page, with the option picked there and where that was", async () => {
    server.tasks = [
      asking("t1", question({ choices: ["Roses", "Tulips"] })),
      asking("t2", question({ id: "q2", prompt: "Which venue?" })),
    ];
    openPage("t1");
    await screen.findByRole("radio", { name: /Tulips/ });

    await over("t1", answered({ words: "Tulips", given_in: "telegram" }));

    expect(await screen.findByText("Answered in Telegram")).toBeTruthy();
    expect(screen.getAllByText("Which flowers?").length).toBeGreaterThan(0);
    fireEvent.click(option(/Roses/));
    expect([option(/Roses/).checked, option(/Tulips/).checked]).toEqual([
      false,
      true,
    ]);
    expect(button(/^(Answer|Choose)/)).toBeNull();
    expect(screen.queryByRole("textbox", { name: /own words/ })).toBeNull();

    // Another change of the task moves nothing either.
    await changed("t1", { state: "on_demand" });
    expect(screen.getByText("Answered in Telegram")).toBeTruthy();

    await moveOn();
    expect(onPage().getByText("Which venue?")).toBeTruthy();
    expect(screen.queryByText("Answered in Telegram")).toBeNull();
  });

  it("goes back to Tasks from the last one", async () => {
    server.tasks = [asking("t1", question())];
    openPage("t1");
    await screen.findByRole("textbox", { name: /own words/ });
    await over(
      "t1",
      answered({ words: "Whatever is in season", given_in: "web" }),
    );
    expect(await screen.findByText("Answered in a chat")).toBeTruthy();
    expect(screen.getByText("answered “Whatever is in season”")).toBeTruthy();
    expect(onPage().getByText("asked you this")).toBeTruthy();
    expect(onPage().queryByText("needs your answer")).toBeNull();
    expect(screen.queryByText("Next")).toBeNull();
    await press("Back to Tasks");
    expect(screen.queryByText("Answered in a chat")).toBeNull();
    expect(onPage().getByText("What GAIA is doing")).toBeTruthy();
  });

  it("says yes, no and later in the words the chat uses", async () => {
    const actions = ["a1", "a2", "a3"].map((id) => ({
      id,
      headline: `Email ${id}`,
      details: [],
      files: [],
    })) as unknown as TaskAskResponse["actions"];
    const approval = question({ kind: "approval", id: "a1", actions });
    const cases: [Partial<LastAnswer>, string][] = [
      [{ about: ["a1", "a2", "a3"], answer: "yes" }, "said yes"],
      [{ about: ["a1", "a3"], answer: "no" }, "said no to 2"],
      [{ about: ["a1"], answer: "later" }, "left this for later"],
    ];
    for (const [given, says] of cases) {
      server.tasks = [asking("t1", approval)];
      openPage("t1");
      await screen.findByRole("checkbox", { name: "Email a1" });
      await over("t1", answered(given));
      expect(await screen.findByText(says)).toBeTruthy();
      expect(screen.getByText("Answered")).toBeTruthy();
      expect(button(/^(Yes|No)/)).toBeNull();
      cleanup();
    }
  });

  it("says a result was read there, and that an app was connected", async () => {
    const result = question({
      kind: "read",
      id: "t1",
      result: "The Loft has a stage.",
    });
    server.tasks = [asking("t1", result)];
    openPage("t1");
    await screen.findByText("The Loft has a stage.");
    await over(
      "t1",
      answered({ about: ["t1"], answer: "yes", given_in: "slack" }),
    );
    expect(await screen.findByText("Read in Slack")).toBeTruthy();
    expect(screen.queryByText(/said yes/)).toBeNull();
    cleanup();

    server.tasks = [
      asking("t1", question({ kind: "connect", connects: "notion" })),
    ];
    openPage("t1");
    await screen.findByRole("button", { name: /Connect/ });
    change("t1", {
      apps: [
        {
          integration_id: "notion",
          name: "Notion",
          is_connected: true,
          is_expired: false,
        },
      ],
    });
    await over("t1", null);
    expect(await screen.findByText("Connected")).toBeTruthy();
  });

  it("says that GAIA no longer needs an ask nobody answered, whatever was answered before it", async () => {
    server.tasks = [asking("t1", question({ choices: ["Roses", "Tulips"] }))];
    openPage("t1");
    await screen.findByRole("radio", { name: /Tulips/ });
    await over("t1", answered({ words: "Tulips", at: "2027-01-03T10:00:00Z" }));
    expect(await screen.findByText("GAIA no longer needs this")).toBeTruthy();
    expect(option(/Tulips/).checked).toBe(false);
    expect(screen.queryByText(/^answered/)).toBeNull();
  });

  it("shows no ticks on things nobody said yes or no to", async () => {
    const actions = ["a1", "a2"].map((id) => ({
      id,
      headline: `Email ${id}`,
      details: [],
      files: [],
    })) as unknown as TaskAskResponse["actions"];
    server.tasks = [
      asking("t1", question({ kind: "approval", id: "a1", actions })),
    ];
    openPage("t1");
    await screen.findByRole("checkbox", { name: "Email a1" });
    await over("t1", null);
    await screen.findByText("GAIA no longer needs this");
    expect(onPage().queryAllByRole("checkbox")).toEqual([]);
    expect(button("Email a2")).toBeTruthy();
  });

  it("asks again when the answer is taken back there", async () => {
    server.tasks = [asking("t1", question({ choices: ["Roses", "Tulips"] }))];
    openPage("t1");
    await screen.findByRole("radio", { name: /Tulips/ });
    await over("t1", answered({ words: "Tulips" }));
    await screen.findByText("Answered");
    await changed("t1", {
      state: "waiting",
      needs: "question",
      ask: question({ choices: ["Roses", "Tulips"] }),
      last_answer: null,
    });
    await waitFor(() => expect(screen.queryByText("Answered")).toBeNull());
    fireEvent.click(option(/Roses/));
    expect(option(/Roses/).checked).toBe(true);
  });

  it("stays on the answered one until you move on to what the task asks next", async () => {
    server.tasks = [asking("t1", question({ choices: ["Roses", "Tulips"] }))];
    openPage("t1");
    await screen.findByRole("radio", { name: /Tulips/ });
    await over("t1", answered({ words: "Tulips" }));
    await screen.findByText("Answered");
    await changed("t1", {
      state: "waiting",
      needs: "question",
      ask: question({
        id: "q9",
        asked_at: "2027-01-04T11:00:00Z",
        prompt: "How many stems?",
      }),
    });
    // The list under the page has the new one, and the page stays.
    await screen.findByText("How many stems?");
    expect(onPage().getByText("Answered")).toBeTruthy();
    expect(onPage().queryByText("How many stems?")).toBeNull();
    await moveOn();
    expect(onPage().getByText("How many stems?")).toBeTruthy();
    expect(screen.queryByText("Answered")).toBeNull();
  });

  it("holds an answered question even when the next one came with the same news", async () => {
    server.tasks = [asking("t1", question({ choices: ["Roses", "Tulips"] }))];
    openPage("t1");
    await screen.findByRole("radio", { name: /Tulips/ });
    // One wait holds every question of a task, so the next one has its id.
    await changed("t1", {
      ask: question({
        asked_at: "2027-01-04T11:00:00Z",
        prompt: "How many stems?",
      }),
      last_answer: answered({ words: "Tulips" }),
    });
    expect(await screen.findByText("Answered")).toBeTruthy();
    expect(option(/Tulips/).checked).toBe(true);
    await moveOn();
    expect(onPage().getByText("How many stems?")).toBeTruthy();
  });

  it("goes on in place when GAIA asks again after its reply to what you asked back", async () => {
    server.tasks = [
      asking("t1", question({ asked_back: "How long do they last?" })),
    ];
    openPage("t1");
    await waitFor(() =>
      expect(onPage().getByText("Which flowers?")).toBeTruthy(),
    );
    await changed("t1", {
      ask: question({
        asked_at: "2027-01-04T11:00:00Z",
        prompt: "Which flowers, then?",
      }),
    });
    await waitFor(() =>
      expect(onPage().getByText("Which flowers, then?")).toBeTruthy(),
    );
    expect(screen.queryByText("GAIA no longer needs this")).toBeNull();
  });

  it("does not turn an answered page into what the task prepares next", async () => {
    const draft = (asked_at: string, body: string) =>
      question({
        kind: "draft",
        id: "t1",
        asked_at,
        prompt: "Send it?",
        draft: {
          to_name: "Dana",
          call_name: "Dana",
          to: ["dana@northwind.example"],
          cc: [],
          subject: "Friday",
          body,
          replies: [],
          is_reworded: false,
        },
      });
    server.tasks = [asking("t1", draft(ASKED_AT, "Friday works."))];
    openPage("t1");
    await screen.findByText("Friday works.");
    await over(
      "t1",
      answered({ about: ["t1"], answer: "yes", given_in: "telegram" }),
    );
    expect(await screen.findByText("said yes")).toBeTruthy();
    await changed("t1", {
      state: "waiting",
      needs: "draft",
      ask: draft("2027-01-04T12:00:00Z", "See you at nine."),
    });
    // The way on leads to it, and the page stays as it is.
    expect(await screen.findByText("Next")).toBeTruthy();
    expect(onPage().getByText("Friday works.")).toBeTruthy();
    expect(onPage().queryByText("See you at nine.")).toBeNull();
  });

  it("still moves on by itself after the answer you give here", async () => {
    server.tasks = [
      asking("t1", question({ choices: ["Roses", "Tulips"] })),
      asking("t2", question({ id: "q2", prompt: "Which venue?" })),
    ];
    openPage("t1");
    fireEvent.click(await screen.findByRole("radio", { name: /Tulips/ }));
    await press(/^Answer: Tulips/);
    await waitFor(() =>
      expect(onPage().getByText("Which venue?")).toBeTruthy(),
    );
    expect(screen.queryByText(/^Answered/)).toBeNull();
    expect(button("Undo")).toBeTruthy();
  });

  // Regression: "Send it" pressed twice sent the next mail too, before anybody had read it.
  it("does not take a second press for an answer to the next one", async () => {
    server.tasks = [
      asking("t1", question({ choices: ["Yes", "No"] })),
      asking(
        "t2",
        question({ id: "q2", prompt: "Pay it?", choices: ["Yes", "No"] }),
      ),
    ];
    openPage("t1");
    await press(/^Yes/);
    await waitFor(() => expect(onPage().getByText("Pay it?")).toBeTruthy());
    await press(/^Yes/);
    expect(server.tasks[1].ask).not.toBeNull();
    const now = Date.now();
    vi.spyOn(Date, "now").mockImplementation(() => now + 1000);
    await press(/^Yes/);
    await waitFor(() => expect(server.tasks[1].ask).toBeNull());
    vi.restoreAllMocks();
  });
});

describe("the list", () => {
  const IDEA = { id: "i1", slug: "chase", title: "Chase replies", apps: [] };
  it("offers something to start with to whoever has nothing, and no empty lists", async () => {
    server.ideas = [IDEA];
    openList();
    expect(await screen.findByText("Hand me anything")).toBeTruthy();
    expect(button(/Chase replies/)).toBeTruthy();
    expect(screen.queryByText("Your to-dos")).toBeNull();
    expect(screen.queryByText("Nothing needs you")).toBeNull();
  });

  it("does not ask for ideas once there is more than GAIA sets up by itself", async () => {
    server.ideas = [IDEA];
    server.tasks = ["a", "b", "c", "d"].map((id) => task(id));
    openList();
    expect(await screen.findByText("Task d")).toBeTruthy();
    expect(screen.queryByText("Hand me anything")).toBeNull();
  });

  it("says why nothing moves while AI usage is used up", async () => {
    server.tasks = [task("a")];
    server.usageBackAt = new Date(Date.now() + 86_400_000).toISOString();
    openList();
    expect(
      await screen.findByText(/GAIA goes on with your tasks tomorrow at/),
    ).toBeTruthy();
  });

  it("plays the guide once, by itself, only for whoever had Todos and Workflows", async () => {
    server.tasks = [task("a", { created_at: "2026-11-01T09:00:00Z" })];
    const { unmount } = openList();
    expect(await screen.findByText("You say what you want")).toBeTruthy();
    for (const _ of ["does it", "asks first", "where it is"])
      fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(
      screen.getByText(/Your todos and workflows are already in them/),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    unmount();
    openList();
    expect(await screen.findByText("Task a")).toBeTruthy();
    expect(screen.queryByText("You say what you want")).toBeNull();
  });
});

describe("tasks nobody touched for weeks", () => {
  const old = (id: string) =>
    task(id, {
      assignee: "user",
      state: "open",
      closes_at: "2027-01-10T10:00:00Z",
    });

  it("stand apart until you keep or close each", async () => {
    server.tasks = [old("a"), old("b"), task("c", { assignee: "user" })];
    openList();
    await press("Keep Task a");
    await press("Close Task b");
    expect(server.tidied).toEqual([
      { task_ids: ["a"], is_kept: true },
      { task_ids: ["b"], is_kept: false },
    ]);
    await waitFor(() =>
      expect(screen.queryByText("Still want these?")).toBeNull(),
    );
    expect(button("Open Task a")).toBeTruthy();
  });

  it("are closed together, the ones not shown too", async () => {
    const ids = ["a", "b", "c", "d", "e", "f", "g"];
    server.tasks = ids.map(old);
    openList();
    expect(
      await screen.findByRole("button", { name: "Close Task e" }),
    ).toBeTruthy();
    expect(button("Close Task f")).toBeNull();
    await press("Close all 7");
    expect(server.tidied).toEqual([{ task_ids: ids, is_kept: false }]);
  });

  it("can be reopened once GAIA closed one", async () => {
    server.tasks = [
      task("a", {
        assignee: "user",
        state: "done",
        completed_at: new Date().toISOString(),
        is_tidied: true,
      }),
    ];
    openList();
    await press("GAIA closed a task nobody touched");
    expect(button("Reopen")).toBeTruthy();
  });
});

describe("words that set GAIA to work", () => {
  const missing: TaskAskResponse = {
    ...question(),
    kind: "connect",
    choices: [],
    prompt: "Connect Google Drive?",
    connects: "googledrive",
    connects_name: "Google Drive",
    // An app that is missing was asked for at no moment of its own.
    asked_at: null,
  };

  it("keep the page, with what GAIA does about them", async () => {
    server.tasks = [
      task("t1", {
        ask: { ...missing, ways: waysFor(missing) },
        needs: "connect",
        conversation_id: CHAT,
      }),
    ];
    openPage("t1");
    const field = await screen.findByRole("textbox", {
      name: "Or say what to use instead",
    });
    fireEvent.change(field, { target: { value: "Look in Dropbox" } });
    await press("Send");
    expect(await screen.findByText("answered “Look in Dropbox”")).toBeTruthy();
    expect(screen.getByText("GAIA is looking into it")).toBeTruthy();
  });
});
