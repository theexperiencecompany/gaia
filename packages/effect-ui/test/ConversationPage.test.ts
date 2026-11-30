import { Query } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect, Layer, Stream } from "effect";
import { FocusComposer } from "../src/pages/chat/ChatPage";
import { ConversationPageNoDeps } from "../src/pages/chat/ConversationPage";
import {
  type ChatTurn,
  ConversationMessage,
  type ConversationModel,
  GetConversation,
  messagesFromApi,
  SendTurn,
  splitMessageByBreaks,
} from "../src/pages/chat/conversationData";
import { ScrollToEnd } from "../src/pages/chat/conversationScroll";
import { Api, type ApiError } from "../src/services/Api";
import {
  createSseFramer,
  openChatStream,
  parseChatStreamData,
} from "../src/services/ChatStream";

const PLACEHOLDER = "What can I do for you today? (Type '/' for tools)";

const props = {
  id: "c1",
  apiBaseUrl: "http://api.test/api/v1",
};

const conversation = {
  conversation_id: "c1",
  description: "Morning plan",
  messages: [
    {
      type: "user",
      response: "Plan my day",
      message_id: "m1",
      date: "2025-01-01T09:00:00.000Z",
    },
    {
      type: "bot",
      response: "Here is the plan.",
      message_id: "m2",
      date: "2025-01-01T09:00:01.000Z",
    },
  ],
};

const landingUser = {
  name: "Ada",
  onboarding: { preferences: { profession: "engineering" } },
};

const emptyIntegrations = { integrations: [] };

const landingQueries = {
  user: landingUser,
  integrations: emptyIntegrations,
};

const emptyModel: ConversationModel = {
  input: "",
  pending: [],
  loadingText: "",
  name: "",
  profession: "",
  greeting: "What's brewing today?",
  suggestions: [
    { prompt: "Help me plan my day", icon: "TaskAdd" },
    { prompt: "What can you actually do for me?", icon: "Sparkles" },
  ],
  integrations: [],
  visibleIcons: 0,
};

/** The turn id of the oldest pending command; the test needs it to address a stream. */
const turnIdOf = (
  pending: ReadonlyArray<{
    readonly command: { readonly args: unknown };
  }>,
): string => {
  const first = pending[0];
  if (first === undefined) throw new Error("expected a pending command");
  return (first.command.args as { readonly turnId: string }).turnId;
};

const pendingTurn = (turnId: string): ChatTurn => ({
  id: turnId,
  role: "bot",
  text: "",
  date: "2025-01-01T09:00:02.000Z",
  loading: true,
  thinking: true,
  error: null,
  streamStart: 0,
  breakPending: false,
});

it("the SSE parser keeps the plain-text frames and drops the rest", () => {
  assert.deepStrictEqual(parseChatStreamData('{"response":"Hello"}'), [
    { type: "delta", text: "Hello" },
  ]);
  assert.deepStrictEqual(parseChatStreamData("[DONE]"), [
    { type: "completed" },
  ]);
  assert.deepStrictEqual(parseChatStreamData('{"keepalive":true}'), [
    { type: "keepalive" },
  ]);
  assert.deepStrictEqual(
    parseChatStreamData('{"message_boundary":{"discarded":true}}'),
    [{ type: "boundary", discarded: true }],
  );
  assert.deepStrictEqual(parseChatStreamData('{"progress":"Searching"}'), [
    { type: "progress", text: "Searching" },
  ]);
  assert.deepStrictEqual(
    parseChatStreamData('{"main_response_complete":true}'),
    [{ type: "main_response_complete" }],
  );
  assert.deepStrictEqual(
    parseChatStreamData('{"tool_data":{"tool_name":"gmail"}}'),
    [],
    "tool frames are not part of the text port",
  );
  // An error frame wins over the content in the same payload, as TurnSession
  // stops dispatching once it has an error.
  assert.deepStrictEqual(
    parseChatStreamData('{"error":"boom","response":"partial"}'),
    [{ type: "error", message: "boom" }],
  );
  assert.deepStrictEqual(parseChatStreamData("not json"), [
    { type: "malformed", raw: "not json" },
  ]);
});

it("the SSE framer holds partial blocks until they complete", () => {
  const framer = createSseFramer();
  assert.deepStrictEqual(
    framer.push('data: {"response":"a"}\n\n' + 'data: {"resp'),
    ['data: {"response":"a"}'],
  );
  assert.deepStrictEqual(framer.push('onse":"b"}\n\n'), [
    'data: {"response":"b"}',
  ]);
  assert.deepStrictEqual(framer.flush(), []);
});

const withFetch = <A, E, R>(
  fake: typeof fetch,
  effect: Effect.Effect<A, E, R>,
): Effect.Effect<A, E, R> =>
  Effect.acquireUseRelease(
    Effect.sync(() => {
      const original = globalThis.fetch;
      globalThis.fetch = fake;
      return original;
    }),
    () => effect,
    (original) =>
      Effect.sync(() => {
        globalThis.fetch = original;
      }),
  );

const sseResponse = (frames: readonly string[]): Response => {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        frames.forEach((frame) => controller.enqueue(encoder.encode(frame)));
        controller.close();
      },
    }),
    { status: 200, headers: { "content-type": "text/event-stream" } },
  );
};

it.effect("openChatStream posts the turn and streams the text frames", () =>
  Effect.gen(function* () {
    const requests: Array<{ url: string; body: string }> = [];
    const fake = (async (input: RequestInfo | URL, init?: RequestInit) => {
      requests.push({ url: String(input), body: String(init?.body ?? "") });
      return sseResponse([
        'data: {"response":"Hel"}\n\n',
        'data: {"response":"lo"}\n\n',
        "data: [DONE]\n\n",
      ]);
    }) as typeof fetch;

    const events = Array.from(
      yield* withFetch(
        fake,
        Stream.runCollect(
          openChatStream({
            apiBaseUrl: "http://api.test/api/v1/",
            conversationId: "c1",
            turnId: "t1",
            message: "Hi",
            history: [{ role: "user", content: "Earlier" }],
          }),
        ),
      ),
    );

    assert.deepStrictEqual(
      events.map((event) => event.type),
      ["delta", "delta", "completed"],
    );
    assert.strictEqual(requests.length, 1);
    assert.strictEqual(requests[0]?.url, "http://api.test/api/v1/chat-stream");
    const body = JSON.parse(requests[0]?.body ?? "{}") as {
      readonly conversation_id: string;
      readonly message: string;
      readonly messages: ReadonlyArray<{ role: string; content: string }>;
      readonly turn_id: string;
    };
    assert.strictEqual(body.conversation_id, "c1");
    assert.strictEqual(body.turn_id, "t1");
    assert.strictEqual(body.message, "Hi");
    assert.deepStrictEqual(body.messages, [
      { role: "user", content: "Earlier" },
    ]);
  }),
);

it.effect("an HTTP failure becomes one error event", () =>
  Effect.gen(function* () {
    const fake = (async () =>
      new Response("boom", { status: 500 })) as typeof fetch;

    const events = Array.from(
      yield* withFetch(
        fake,
        Stream.runCollect(
          openChatStream({
            apiBaseUrl: "http://api.test/api/v1",
            conversationId: "c1",
            turnId: "t1",
            message: "Hi",
            history: [],
          }),
        ),
      ),
    );

    assert.deepStrictEqual(events, [{ type: "error", message: "boom" }]);
  }),
);

it.effect("a stream that ends without the sentinel is a failure", () =>
  Effect.gen(function* () {
    const fake = (async () =>
      sseResponse(['data: {"response":"half"}\n\n'])) as typeof fetch;

    const events = Array.from(
      yield* withFetch(
        fake,
        Stream.runCollect(
          openChatStream({
            apiBaseUrl: "http://api.test/api/v1",
            conversationId: "c1",
            turnId: "t1",
            message: "Hi",
            history: [],
          }),
        ),
      ),
    );

    assert.deepStrictEqual(
      events.map((event) => event.type),
      ["delta", "error"],
    );
  }),
);

it.effect("a close after main_response_complete is not a truncation", () =>
  Effect.gen(function* () {
    const fake = (async () =>
      sseResponse([
        'data: {"response":"done"}\n\n',
        'data: {"main_response_complete":true}\n\n',
      ])) as typeof fetch;

    const events = Array.from(
      yield* withFetch(
        fake,
        Stream.runCollect(
          openChatStream({
            apiBaseUrl: "http://api.test/api/v1",
            conversationId: "c1",
            turnId: "t1",
            message: "Hi",
            history: [],
          }),
        ),
      ),
    );

    assert.deepStrictEqual(
      events.map((event) => event.type),
      ["delta", "main_response_complete"],
    );
  }),
);

it("the text sentinel splits a turn into bubbles", () => {
  assert.deepStrictEqual(
    splitMessageByBreaks(" one <NEW_MESSAGE_BREAK> two <NEW_MESSAGE_BREAK> "),
    ["one", "two"],
  );
  assert.deepStrictEqual(splitMessageByBreaks("   "), []);
  assert.deepStrictEqual(splitMessageByBreaks("no sentinel"), ["no sentinel"]);
});

it("messagesFromApi drops empty bots, emoji acks and email-processing text", () => {
  const turns = messagesFromApi({
    is_system_generated: true,
    system_purpose: "email_processing",
    messages: [
      { type: "user", response: "hi", message_id: "u1" },
      { type: "bot", response: "" },
      { type: "bot", response: "👍", kind: "emoji_ack" },
      { type: "bot", response: "should not show" },
    ],
  });
  assert.deepStrictEqual(
    turns.map((turn) => [turn.role, turn.text]),
    [["user", "hi"]],
  );

  const plain = messagesFromApi({
    messages: [
      { type: "user", response: "hi", message_id: "u1" },
      { type: "bot", response: "", message_id: "b1", error: "boom" },
      { type: "bot", response: "", message_id: "b2" },
    ],
  });
  assert.deepStrictEqual(
    plain.map((turn) => [turn.id, turn.text, turn.error]),
    [
      ["u1", "hi", null],
      ["b1", "", "boom"],
    ],
  );
});

it.effect("GetConversation requests /conversations/{id}", () =>
  Effect.gen(function* () {
    const paths: string[] = [];
    const FakeApi = Layer.succeed(
      Api,
      Api.of({
        request: <A>(path: string): Effect.Effect<A, ApiError> =>
          Effect.sync(() => {
            paths.push(path);
            return conversation as A;
          }),
      }),
    );

    const fetched = yield* Effect.gen(function* () {
      const get = yield* GetConversation;
      return yield* get({ id: "c 1" });
    }).pipe(Effect.provide(GetConversation.layer.pipe(Layer.provide(FakeApi))));

    assert.deepStrictEqual(paths, ["/conversations/c%201"]);
    assert.strictEqual(fetched.description, "Morning plan");
  }).pipe(Effect.provide(Query.layer())),
);

it.effect("the loaded conversation renders both bubbles and the composer", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
    scene.given(emptyModel, { ...landingQueries, conversation });
    scene.expectMount(FocusComposer());
    scene.expectMount(ScrollToEnd());

    scene.expect(Locator.text("Plan my day")).toExist();
    scene.expect(Locator.text("Here is the plan.")).toExist();
    scene.expect(HtmlLocator.role("img", { name: "GAIA Logo" })).toExist();
    scene.expect(HtmlLocator.placeholder(PLACEHOLDER)).toExist();
    scene.expect(HtmlLocator.placeholder(PLACEHOLDER)).toHaveValue("");
    scene
      .expect(HtmlLocator.role("button", { name: "Send message" }))
      .toBeDisabled();
    scene
      .expect(Locator.attr("data-slot", "message-scroller"))
      .toHaveAttribute("aria-busy", "false");
  }),
);

it("messagesFromApi keeps the tool names a message carries", () => {
  const turns = messagesFromApi({
    conversation_id: "c1",
    messages: [
      {
        type: "bot",
        response: "Checked your inbox.",
        message_id: "m1",
        tool_data: [
          { tool_name: "search_gmail", tool_category: "mail" },
          { tool_name: "notify_user", tool_category: "notification" },
        ],
      },
      {
        type: "user",
        response: "Thanks",
        message_id: "m2",
        tool_data: [{ tool_name: null, tool_category: null }],
      },
    ],
  });

  assert.deepStrictEqual(turns[0]?.tools, ["search_gmail", "notify_user"]);
  assert.deepStrictEqual(turns[1]?.tools, []);
});

it.effect("an OpenUI block renders a labelled gap instead of the fence", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
    scene.given(emptyModel, {
      ...landingQueries,
      conversation: {
        conversation_id: "c1",
        messages: [
          {
            type: "bot",
            response: 'Before.\n:::openui\nCard({ title: "Hi" })\n:::\nAfter.',
            message_id: "m1",
          },
        ],
      },
    });
    scene.expectMount(FocusComposer());
    scene.expectMount(ScrollToEnd());

    scene.expect(Locator.attr("data-card-fallback", "openui")).toExist();
    scene.expect(Locator.text("Generative UI card")).toExist();
    scene.expect(Locator.text('Card({ title: "Hi" })')).toExist();
    scene.expect(Locator.text("Before.")).toExist();
    scene.expect(Locator.text("After.")).toExist();
    scene.expect(Locator.text(":::openui")).toHaveCount(0);
  }),
);

it.effect(
  "stored tool results render as a labelled name list, not a card",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
      scene.given(emptyModel, {
        ...landingQueries,
        conversation: {
          conversation_id: "c1",
          messages: [
            {
              type: "bot",
              response: "Checked your inbox.",
              message_id: "m1",
              tool_data: [{ tool_name: "search_gmail", tool_category: "mail" }],
            },
          ],
        },
      });
      scene.expectMount(FocusComposer());
      scene.expectMount(ScrollToEnd());

      scene.expect(Locator.attr("data-card-fallback", "tool")).toExist();
      scene.expect(Locator.text("1 tool result")).toExist();
      scene.expect(Locator.text("search_gmail")).toExist();
    }),
);

it.effect("while the conversation loads it paints the new-chat landing", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
    scene.given(emptyModel, { ...landingQueries });
    scene.expectMount(FocusComposer());

    // A loading transcript is the landing, as React's hasMessages-only layout.
    scene.expect(Locator.text("Help me plan my day")).toExist();
    scene.expect(Locator.attr("data-slot", "message-scroller")).toHaveCount(0);
    scene.keepPending("conversation");
  }),
);

it.effect("sending a message posts the turn and appends the deltas", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
    scene.given(emptyModel, { ...landingQueries, conversation });
    scene.expectMount(FocusComposer());
    scene.expectMount(ScrollToEnd());

    scene.type(HtmlLocator.placeholder(PLACEHOLDER), "Plan my afternoon");
    scene.click(HtmlLocator.role("button", { name: "Send message" }));
    scene.expectExact(SendTurn);

    const command = scene.pending[0]?.command;
    if (command === undefined) throw new Error("expected a pending SendTurn");
    const args = command.args as {
      readonly conversationId: string;
      readonly turnId: string;
      readonly text: string;
      readonly history: ReadonlyArray<{ role: string; content: string }>;
    };
    assert.strictEqual(args.conversationId, "c1");
    assert.strictEqual(args.text, "Plan my afternoon");
    assert.deepStrictEqual(args.history, [
      { role: "user", content: "Plan my day" },
      { role: "assistant", content: "Here is the plan." },
    ]);

    scene.expect(Locator.text("Plan my afternoon")).toExist();
    // The send button becomes Stop while the empty turn streams.
    scene
      .expect(HtmlLocator.role("button", { name: "Stop generation" }))
      .toExist();
    scene.expect(Locator.text("GAIA is thinking...")).toExist();

    scene.next(
      SendTurn,
      ConversationMessage.StreamDelta({ turnId: args.turnId, text: "First" }),
    );
    scene.expect(Locator.text("First")).toExist();
    scene.next(
      SendTurn,
      ConversationMessage.StreamDelta({ turnId: args.turnId, text: " answer" }),
    );
    scene.expect(Locator.text("First answer")).toExist();

    scene.next(
      SendTurn,
      ConversationMessage.StreamCompleted({ turnId: args.turnId }),
    );
    scene.end(SendTurn);

    scene.expect(Locator.text("First answer")).toExist();
    scene.expect(Locator.text("GAIA is thinking...")).toBeAbsent();
    scene
      .expect(HtmlLocator.role("button", { name: "Stop generation" }))
      .toBeAbsent();
  }),
);

it.effect("a discarded boundary retracts the handoff preamble", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ConversationPageNoDeps, props);
    story.given(emptyModel, { ...landingQueries, conversation });

    story.send(ConversationMessage.UpdatedInput({ text: "Run it" }));
    story.send(ConversationMessage.PressedSubmit());
    story.expectExact(SendTurn);
    const turnId = turnIdOf(story.pending);

    story.next(
      SendTurn,
      ConversationMessage.StreamDelta({ turnId, text: "I will call a tool." }),
    );
    story.next(
      SendTurn,
      ConversationMessage.StreamBoundary({ turnId, discarded: true }),
    );
    story.next(
      SendTurn,
      ConversationMessage.StreamDelta({ turnId, text: "Done." }),
    );
    story.next(SendTurn, ConversationMessage.StreamCompleted({ turnId }));
    story.end(SendTurn);

    const bot = story.model.pending.find((turn) => turn.role === "bot");
    assert.strictEqual(bot?.text, "Done.");
  }),
);

it.effect("stop interrupts the stream and keeps the partial answer", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ConversationPageNoDeps, props);
    story.given(emptyModel, { ...landingQueries, conversation });

    story.send(ConversationMessage.UpdatedInput({ text: "Write a long one" }));
    story.send(ConversationMessage.PressedSubmit());
    story.expectExact(SendTurn);
    const turnId = turnIdOf(story.pending);
    story.next(
      SendTurn,
      ConversationMessage.StreamDelta({ turnId, text: "Partial" }),
    );
    story.send(ConversationMessage.PressedStop());

    assert.strictEqual(story.interrupted.length, 1);
    const bot = story.model.pending.find((turn) => turn.role === "bot");
    assert.strictEqual(bot?.text, "Partial");
    assert.isFalse(bot?.loading);
  }),
);

it.effect(
  "a failed stream shows the error bubble and gives the prompt back",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(ConversationPageNoDeps, props);
      story.given(emptyModel, { ...landingQueries, conversation });

      story.send(ConversationMessage.UpdatedInput({ text: "Try this" }));
      story.send(ConversationMessage.PressedSubmit());
      story.expectExact(SendTurn);
      const turnId = turnIdOf(story.pending);
      story.next(
        SendTurn,
        ConversationMessage.StreamFailed({ turnId, message: "Network down" }),
      );
      story.end(SendTurn);

      const bot = story.model.pending.find((turn) => turn.role === "bot");
      assert.strictEqual(bot?.error, "Network down");
      assert.isFalse(bot?.loading);
      assert.strictEqual(story.model.input, "Try this");

      const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
      scene.given(story.model, { ...landingQueries, conversation });
      scene.expectMount(FocusComposer());
      scene.expectMount(ScrollToEnd());
      scene.expect(Locator.text("This response failed")).toExist();
      scene.expect(Locator.text("Network down")).toExist();
    }),
);

it.effect("the stop button appears only while an empty turn streams", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
    scene.given(
      {
        ...emptyModel,
        pending: [pendingTurn("t1")],
      },
      { ...landingQueries, conversation },
    );
    scene.expectMount(FocusComposer());
    scene.expectMount(ScrollToEnd());

    scene
      .expect(HtmlLocator.role("button", { name: "Stop generation" }))
      .toExist();
    scene.expect(Locator.text("GAIA is thinking...")).toExist();

    scene.type(HtmlLocator.placeholder(PLACEHOLDER), "Steer");
    scene
      .expect(HtmlLocator.role("button", { name: "Send message" }))
      .toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Stop generation" }))
      .toBeAbsent();
  }),
);

it.effect("a load failure falls back to the landing, as React does", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
    scene.given(emptyModel, { ...landingQueries });
    scene.expectMount(FocusComposer());
    scene.loadFailed("conversation", {
      _tag: "ApiError",
      status: 500,
      message: "boom",
    } as ApiError);

    scene.expect(Locator.text("Help me plan my day")).toExist();
    scene.expect(Locator.text("Failed to load conversation")).toHaveCount(0);
    scene.expect(HtmlLocator.placeholder(PLACEHOLDER)).toHaveValue("");
  }),
);

it.effect("a 404 falls back to the landing, as React does", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConversationPageNoDeps, props);
    scene.given(emptyModel, { ...landingQueries });
    scene.expectMount(FocusComposer());
    scene.loadFailed("conversation", {
      _tag: "ApiError",
      status: 404,
      message: "missing",
    } as ApiError);

    // React's sync deletes a missing conversation and paints the new chat.
    scene.expect(Locator.text("Help me plan my day")).toExist();
    scene.expect(Locator.text("Conversation not found")).toHaveCount(0);
    scene
      .expect(HtmlLocator.role("button", { name: "Start a new chat" }))
      .toHaveCount(0);
  }),
);
