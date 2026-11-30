import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  ApplyEmailAction,
  InjectMailBody,
  MailMessage,
  MailPageNoDeps,
  SyncMailUrl,
  WatchMailEscape,
  WatchMailScroll,
  WatchMailViewport,
} from "../src/pages/mail/MailPage";
import { messagesPath } from "../src/pages/mail/mailData";

const noonToday = new Date(new Date().setHours(12, 0, 0, 0)).toISOString();
const noonYesterday = new Date(
  new Date().setHours(12, 0, 0, 0) - 24 * 60 * 60 * 1000,
).toISOString();

const todayEmail = {
  id: "mail-1",
  from: "Ada Lovelace <ada@gaia.local>",
  subject: "Design review notes",
  time: noonToday,
  labelIds: ["UNREAD", "INBOX"],
};

const yesterdayEmail = {
  id: "mail-2",
  from: "Grace Hopper <grace@gaia.local>",
  subject: "Compiler handoff",
  time: noonYesterday,
  labelIds: ["INBOX"],
};

const bodyHtml = "<p>Ada sent the review notes.</p>";
const bodyDetail = {
  ...todayEmail,
  payload: {
    parts: [
      {
        mimeType: "text/html",
        body: { data: Buffer.from(bodyHtml, "utf8").toString("base64") },
      },
    ],
  },
};

/** `init`'s Model in the node test environment. */
const initialModel = {
  selected: [],
  mobile: false,
  height: 600,
  reader: null,
};

/** An infinite query's pages, plus the bulk analysis the list asks for. */
const pages = (
  emails: readonly (typeof todayEmail | typeof yesterdayEmail)[],
  nextPageToken: string | null = null,
  analysis: readonly string[] = [],
) => ({
  emails: [{ emails, nextPageToken }],
  analysis,
});

it.effect("a loaded page renders sections, senders and subjects", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, pages([todayEmail, yesterdayEmail]));
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));

    scene.expect(Locator.text("Today")).toExist();
    scene.expect(Locator.text("Yesterday")).toExist();
    scene.expect(Locator.text("Ada Lovelace")).toExist();
    scene.expect(Locator.text("Grace Hopper")).toExist();
    scene.expect(Locator.text(todayEmail.subject)).toExist();
    scene.expect(Locator.text(yesterdayEmail.subject)).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Select email" }))
      .toHaveCount(2);
    scene
      .expect(
        HtmlLocator.role("button", {
          name: `Open email: ${todayEmail.subject}`,
        }),
      )
      .toExist();
  }),
);

it.effect("an empty inbox renders the list with no rows", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, pages([]));
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));

    scene
      .expect(HtmlLocator.role("button", { name: "Select email" }))
      .toHaveCount(0);
    scene.expect(Locator.text("Today")).toHaveCount(0);
    scene.expect(Locator.text("Failed to load emails")).toHaveCount(0);
  }),
);

it.effect("clicking a row's selection box shows the bulk toolbar", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, pages([todayEmail]));
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));

    scene.click(HtmlLocator.role("button", { name: "Select email" }));
    scene.expectMount(WatchMailScroll({ enabled: false }));

    scene.expect(Locator.text("1 selected")).toExist();
    scene.expect(Locator.text("Clear selection")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Deselect email" }))
      .toExist();

    scene.click(Locator.text("Clear selection"));
    scene.expectMount(WatchMailScroll({ enabled: false }));

    scene.expect(Locator.text("1 selected")).toHaveCount(0);
    scene
      .expect(HtmlLocator.role("button", { name: "Deselect email" }))
      .toHaveCount(0);
  }),
);

it.effect("the bulk toolbar issues one action for every selected email", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MailPageNoDeps, {});
    story.given(initialModel, pages([todayEmail, yesterdayEmail]));

    story.send(MailMessage.ToggledSelection({ id: todayEmail.id }));
    story.send(MailMessage.ToggledSelection({ id: yesterdayEmail.id }));
    assert.deepStrictEqual(story.model.selected, [
      todayEmail.id,
      yesterdayEmail.id,
    ]);

    story.send(
      MailMessage.RequestedBulkAction({
        action: "read",
        ids: [todayEmail.id, yesterdayEmail.id],
      }),
    );

    story.expectExact(ApplyEmailAction);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      action: "read",
      ids: [todayEmail.id, yesterdayEmail.id],
    });
    assert.deepStrictEqual(story.model.selected, []);

    story.resolve(ApplyEmailAction, Component.noop);
  }),
);

it.effect("a row's hover action stars that email", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MailPageNoDeps, {});
    story.given(initialModel, pages([todayEmail]));

    story.send(
      MailMessage.RequestedRowAction({ action: "star", id: todayEmail.id }),
    );

    story.expectExact(ApplyEmailAction);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      action: "star",
      ids: [todayEmail.id],
    });

    story.resolve(ApplyEmailAction, Component.noop);
  }),
);

it.effect("opening an unread email marks it read and opens the reader", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MailPageNoDeps, {});
    story.given(initialModel, pages([todayEmail]));

    story.send(
      MailMessage.RequestedOpen({
        id: todayEmail.id,
        unread: true,
      }),
    );

    assert.deepStrictEqual(story.model.reader, {
      id: todayEmail.id,
      threadId: null,
    });
    story.keepPending("opened");
    story.expectExact(ApplyEmailAction);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      action: "read",
      ids: [todayEmail.id],
    });

    story.resolve(ApplyEmailAction, Component.noop);

    story.send(MailMessage.RequestedClose());

    assert.deepStrictEqual(story.model.reader, null);
  }),
);

it.effect("a read email opens without another mark-as-read call", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MailPageNoDeps, {});
    story.given(initialModel, pages([yesterdayEmail]));

    story.send(
      MailMessage.RequestedOpen({
        id: yesterdayEmail.id,
        unread: false,
      }),
    );

    assert.deepStrictEqual(story.model.reader, {
      id: yesterdayEmail.id,
      threadId: null,
    });
    assert.deepStrictEqual(story.pending, []);
    story.keepPending("opened");
  }),
);

it.effect("clicking a row opens its reader", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, pages([yesterdayEmail]));
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));

    scene.click(
      HtmlLocator.role("button", {
        name: `Open email: ${yesterdayEmail.subject}`,
      }),
    );

    scene.expect(HtmlLocator.role("dialog")).toExist();
    scene.expect(Locator.text(yesterdayEmail.subject)).toExist();
    scene.expect(Locator.text("Grace Hopper")).toExist();
    scene.expectMount(SyncMailUrl({ id: yesterdayEmail.id }));
    scene.expectMount(WatchMailEscape());
    scene.expectMount(InjectMailBody({ html: "" }));
    scene.keepPending("opened");
  }),
);

it.effect("the reader renders the subject, sender and decoded body", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(
      { ...initialModel, reader: { id: todayEmail.id, threadId: null } },
      { ...pages([todayEmail]), opened: bodyDetail },
    );
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));
    scene.expectMount(SyncMailUrl({ id: todayEmail.id }));
    scene.expectMount(WatchMailEscape());
    scene.expectMount(InjectMailBody({ html: bodyHtml }));

    scene.expect(HtmlLocator.role("dialog")).toExist();
    scene
      .expect(HtmlLocator.role("dialog"))
      .toHaveAccessibleName(todayEmail.subject);
    scene.expect(Locator.text(todayEmail.subject)).toExist();
    scene.expect(Locator.text("Ada Lovelace")).toExist();
    scene.expect(Locator.text("ada@gaia.local")).toExist();
  }),
);

it.effect("closing the reader returns to the list", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(
      { ...initialModel, reader: { id: todayEmail.id, threadId: null } },
      { ...pages([todayEmail]), opened: bodyDetail },
    );
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));
    scene.expectMount(SyncMailUrl({ id: todayEmail.id }));
    scene.expectMount(WatchMailEscape());
    scene.expectMount(InjectMailBody({ html: bodyHtml }));

    scene.click(HtmlLocator.role("button", { name: "Close" }));

    scene.expect(HtmlLocator.role("dialog")).toHaveCount(0);
    scene.expect(Locator.text(todayEmail.subject)).toExist();
  }),
);

it.effect("a thread renders each message in time order", () =>
  Effect.gen(function* () {
    const later = {
      ...todayEmail,
      id: "mail-3",
      from: "Katherine Johnson <katherine@gaia.local>",
      subject: "Re: Design review notes",
      time: noonToday,
      payload: {
        parts: [
          {
            mimeType: "text/html",
            body: {
              data: Buffer.from("<p>Later message</p>").toString("base64"),
            },
          },
        ],
      },
    };
    const earlier = {
      ...yesterdayEmail,
      id: "mail-4",
      from: "Grace Hopper <grace@gaia.local>",
      subject: "Design review notes",
      time: noonYesterday,
      payload: {
        parts: [
          {
            mimeType: "text/html",
            body: {
              data: Buffer.from("<p>Earlier message</p>").toString("base64"),
            },
          },
        ],
      },
    };

    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(
      { ...initialModel, reader: { id: todayEmail.id, threadId: "thread-1" } },
      {
        ...pages([todayEmail]),
        opened: bodyDetail,
        thread: [later, earlier],
      },
    );
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));
    scene.expectMount(SyncMailUrl({ id: todayEmail.id }));
    scene.expectMount(WatchMailEscape());
    scene.expectMount(InjectMailBody({ html: "<p>Earlier message</p>" }));
    scene.expectMount(InjectMailBody({ html: "<p>Later message</p>" }));

    scene.expect(Locator.text("Grace Hopper")).toExist();
    scene.expect(Locator.text("Katherine Johnson")).toExist();
    scene.expect(Locator.text("Loading conversation...")).toHaveCount(0);
    // The Reply buttons are painted for parity; the TipTap composer they open
    // is still React-only, so no editable content follows them.
    scene.expect(Locator.attr("contenteditable", "true")).toHaveCount(0);
  }),
);

it.effect("a thread still loading shows the conversation spinner", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(
      { ...initialModel, reader: { id: todayEmail.id, threadId: "thread-1" } },
      { ...pages([todayEmail]), opened: bodyDetail },
    );
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));
    scene.expectMount(SyncMailUrl({ id: todayEmail.id }));
    scene.expectMount(WatchMailEscape());
    scene.expectMount(InjectMailBody({ html: bodyHtml }));

    scene.expect(Locator.text("Loading conversation...")).toExist();
    scene.keepPending("thread");
  }),
);

it.effect("the pagination request carries the page token", () =>
  Effect.sync(() => {
    assert.strictEqual(messagesPath(null), "/gmail/messages?max_results=20");
    assert.strictEqual(
      messagesPath("0912/3456"),
      "/gmail/messages?max_results=20&pageToken=0912%2F3456",
    );
  }),
);

it.effect("a page with a next token asks for the next page", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MailPageNoDeps, {});
    story.given(initialModel, pages([todayEmail], "page-2"));

    assert.deepStrictEqual(story.loadingMore, []);

    story.send(MailMessage.RequestedLoadMore());

    assert.deepStrictEqual(story.loadingMore, ["emails"]);

    story.loadedMore("emails", {
      emails: [yesterdayEmail],
      nextPageToken: null,
    });

    assert.deepStrictEqual(story.loadingMore, []);
    story.keepPending("analysis");
  }),
);

it.effect("a last page ignores a load more", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MailPageNoDeps, {});
    story.given(initialModel, pages([todayEmail]));

    story.send(MailMessage.RequestedLoadMore());

    assert.deepStrictEqual(story.loadingMore, []);
  }),
);

it.effect("every page's rows render in one list", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, {
      emails: [
        { emails: [todayEmail], nextPageToken: "page-2" },
        { emails: [yesterdayEmail], nextPageToken: null },
      ],
      analysis: [],
    });
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: false }));

    scene.expect(Locator.text(todayEmail.subject)).toExist();
    scene.expect(Locator.text(yesterdayEmail.subject)).toExist();
    scene.expect(Locator.text("Today")).toExist();
  }),
);

it.effect("a list with a next page renders the loader row", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, pages([todayEmail], "page-2"));
    scene.expectMount(WatchMailViewport());
    scene.expectMount(WatchMailScroll({ enabled: true }));

    scene.expect(HtmlLocator.role("img", { name: "GAIA Logo" })).toHaveCount(1);
  }),
);
