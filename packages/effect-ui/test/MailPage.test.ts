import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  ApplyEmailAction,
  MailMessage,
  MailPageNoDeps,
  WatchMailViewport,
} from "../src/pages/mail/MailPage";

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

/** `init`'s Model in the node test environment. */
const initialModel = { selected: [], mobile: false, height: 600 };

const page = (
  emails: ReadonlyArray<typeof todayEmail | typeof yesterdayEmail>,
) => ({
  emails: { emails, nextPageToken: null },
  analysis: [],
});

it.effect("a loaded page renders sections, senders and subjects", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, page([todayEmail, yesterdayEmail]));
    scene.expectMount(WatchMailViewport());

    scene.expect(Locator.text("Today")).toExist();
    scene.expect(Locator.text("Yesterday")).toExist();
    scene.expect(Locator.text("Ada Lovelace")).toExist();
    scene.expect(Locator.text("Grace Hopper")).toExist();
    scene.expect(Locator.text(todayEmail.subject)).toExist();
    scene.expect(Locator.text(yesterdayEmail.subject)).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Select email" }))
      .toHaveCount(2);
  }),
);

it.effect("an empty inbox renders the list with no rows", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MailPageNoDeps, {});
    scene.given(initialModel, page([]));
    scene.expectMount(WatchMailViewport());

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
    scene.given(initialModel, page([todayEmail]));
    scene.expectMount(WatchMailViewport());

    scene.click(HtmlLocator.role("button", { name: "Select email" }));

    scene.expect(Locator.text("1 selected")).toExist();
    scene.expect(Locator.text("Clear selection")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Deselect email" }))
      .toExist();

    scene.click(Locator.text("Clear selection"));

    scene.expect(Locator.text("1 selected")).toHaveCount(0);
    scene
      .expect(HtmlLocator.role("button", { name: "Deselect email" }))
      .toHaveCount(0);
  }),
);

it.effect("the bulk toolbar issues one action for every selected email", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MailPageNoDeps, {});
    story.given(initialModel, page([todayEmail, yesterdayEmail]));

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
    story.given(initialModel, page([todayEmail]));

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
