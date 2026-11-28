import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  ConnectPlatform,
  DisconnectPlatform,
  SettingsLinkedAccountsMessage,
  SettingsLinkedAccountsPageNoDeps,
} from "../src/pages/settings/SettingsLinkedAccountsPage";

const hosted = { deployment: { bills: true } };
const pro = { plan_type: "pro" };
const free = { plan_type: "free" };
const noLinks = { platform_links: {} };
const initialModel = { connectingPlatform: null };

it.effect("the unconnected rows and the how-it-works list render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsLinkedAccountsPageNoDeps, {});
    scene.given(initialModel, {
      links: noLinks,
      deployment: hosted,
      subscription: pro,
    });

    scene
      .expect(
        Locator.text(
          "Connect your messaging platforms to use GAIA from anywhere.",
        ),
      )
      .toExist();
    for (const name of [
      "Telegram",
      "WhatsApp",
      "iMessage",
      "Slack",
      "Discord",
    ]) {
      scene.expect(Locator.text(name, { exact: true })).toExist();
    }
    scene.expect(Locator.text("Chat with GAIA on Telegram")).toExist();
    scene.expect(Locator.text("How it works")).toExist();
    scene.expect(Locator.text("/gaia", { exact: true })).toExist();

    // One flat Connect button per platform, all enabled once links load.
    scene
      .expect(HtmlLocator.role("button", { name: "Connect" }))
      .toHaveCount(5);
    scene.expect(Locator.attr("disabled", "")).toBeAbsent();
    scene.expect(Locator.text("Connected")).toBeAbsent();
    scene.expect(Locator.text("Pro", { exact: true })).toBeAbsent();
  }),
);

it.effect("a linked platform shows the connected badge and account label", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsLinkedAccountsPageNoDeps, {});
    scene.given(initialModel, {
      links: {
        platform_links: {
          telegram: {
            connectedAt: "2026-11-01T10:00:00.000Z",
            displayName: "Ada Lovelace",
            platform: "telegram",
            platformUserId: "42",
            username: "ada",
          },
        },
      },
      deployment: hosted,
      subscription: pro,
    });

    scene.expect(Locator.text("Connected")).toExist();
    scene
      .expect(
        Locator.text(
          "Message your bot on Telegram to chat with GAIA · Ada Lovelace (@ada)",
        ),
      )
      .toExist();
    scene.expect(HtmlLocator.role("button", { name: "Disconnect" })).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Connect" }))
      .toHaveCount(4);
  }),
);

it.effect("a free account on a billing instance sees the Pro chip", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsLinkedAccountsPageNoDeps, {});
    scene.given(initialModel, {
      links: noLinks,
      deployment: hosted,
      subscription: free,
    });

    // Only iMessage is premium.
    scene
      .expect(
        Locator.attr(
          "class",
          "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-warning/20 text-warning-700 dark:text-warning",
        ),
      )
      .toHaveCount(1);
  }),
);

it.effect("a self-host instance never shows the Pro chip", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsLinkedAccountsPageNoDeps, {});
    scene.given(initialModel, {
      links: noLinks,
      deployment: { deployment: { bills: false } },
      subscription: free,
    });

    scene.expect(Locator.text("Pro", { exact: true })).toBeAbsent();
  }),
);

it.effect(
  "the first paint disables every Connect button until links load",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(SettingsLinkedAccountsPageNoDeps, {});
      scene.given(initialModel, { deployment: hosted, subscription: pro });

      scene
        .expect(HtmlLocator.role("button", { name: "Connect" }))
        .toHaveCount(5);
      scene.expect(Locator.attr("disabled", "")).toHaveCount(5);

      scene.loaded("links", noLinks);
      scene.expect(Locator.attr("disabled", "")).toBeAbsent();
    }),
);

it.effect(
  "connecting a platform issues the POST and holds the row's spinner",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(SettingsLinkedAccountsPageNoDeps, {});
      story
        .loaded("links", noLinks)
        .loaded("deployment", hosted)
        .loaded("subscription", pro);

      story.send(
        SettingsLinkedAccountsMessage.PressedConnect({ platform: "telegram" }),
      );

      story.expectExact(ConnectPlatform);
      assert.deepStrictEqual(story.pending[0]?.command.args, {
        platform: "telegram",
      });
      assert.strictEqual(story.model.connectingPlatform, "telegram");

      story.resolve(
        ConnectPlatform,
        SettingsLinkedAccountsMessage.FinishedConnect({ platform: "telegram" }),
      );
      assert.isNull(story.model.connectingPlatform);
    }),
);

it.effect("disconnecting issues the DELETE", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsLinkedAccountsPageNoDeps, {});
    story
      .loaded("links", noLinks)
      .loaded("deployment", hosted)
      .loaded("subscription", pro);

    story.send(
      SettingsLinkedAccountsMessage.PressedDisconnect({ platform: "telegram" }),
    );

    story.expectExact(DisconnectPlatform);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      platform: "telegram",
    });

    story.resolve(
      DisconnectPlatform,
      SettingsLinkedAccountsMessage.FinishedDisconnect(),
    );
  }),
);
