import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  ApproveDeviceMessage,
  ApproveDevicePageNoDeps,
} from "../src/pages/app/ApproveDevicePage";
import {
  FileIconsMessage,
  FileIconsPageNoDeps,
} from "../src/pages/app/FileIconsPage";
import {
  LinkPlatformMessage,
  LinkPlatformPageNoDeps,
} from "../src/pages/app/LinkPlatformPage";

/**
 * The small authenticated utilities' resting trees. `/file-icons` paints the
 * whole 19-format set plus the sample chips and removes a chip locally;
 * `/settings/devices/approve` paints the CLI guide, the eight OTP slots and the
 * disabled approve button, and hides the guide when `?code=` prefilled the
 * code; `/auth/link-platform` paints the invalid and connect cards.
 *
 * This file is named apart from the marketing `UtilityPages.test.ts` because
 * both were built in the same worktree; it covers only `pages/app`.
 */

// ---------------------------------------------------------------------------
// /file-icons
// ---------------------------------------------------------------------------

it.effect("file icons: the header, the 19-format set and the chips", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FileIconsPageNoDeps, {});

    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("Composer file icons");
    scene
      .expect(Locator.text("Dev prototype"))
      .toHaveAttribute(
        "class",
        "mb-2 text-xs font-medium tracking-widest text-primary uppercase",
      );

    // 19 catalogue icons plus one per sample chip.
    scene.expect(Locator.attr("role", "img")).toHaveCount(19 + 14);
    scene.expect(Locator.attr("aria-label", "PDF file")).toHaveCount(2);
    scene.expect(Locator.text("application/pdf")).toExist();
    scene.expect(Locator.text("image/bmp")).toExist();

    scene
      .expect(
        Locator.inside(
          Locator.attr("aria-label", "BMP file"),
          Locator.attr(
            "class",
            "pointer-events-none absolute flex flex-col items-center",
          ),
        ),
      )
      .toHaveAttribute("style", /left:9\.375%/);

    scene
      .expect(Locator.text("annual-report.pdf"))
      .toHaveAttribute("class", "truncate text-sm font-medium text-white");
    scene
      .expect(Locator.text("quarterly-sales..."))
      .toHaveAttribute("class", "truncate text-sm font-medium text-white");
    scene
      .expect(Locator.text("2.4 MB"))
      .toHaveAttribute("class", "text-xs text-zinc-400");
    scene.expect(Locator.text("1.5 MB")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: /Remove / }))
      .toHaveCount(14);
  }),
);

it.effect("file icons: pressing a chip's remove button drops it", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FileIconsPageNoDeps, {});

    scene.expect(Locator.text("annual-report.pdf")).toExist();
    scene.click(
      HtmlLocator.role("button", { name: "Remove annual-report.pdf" }),
    );

    scene.expect(Locator.text("annual-report.pdf")).toHaveCount(0);
    scene.expect(Locator.attr("role", "img")).toHaveCount(19 + 13);
    scene
      .expect(HtmlLocator.role("button", { name: /Remove / }))
      .toHaveCount(13);
  }),
);

it.effect("file icons: the removal is the page's only Model change", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(FileIconsPageNoDeps, {});

    assert.deepStrictEqual(story.model, { removed: [] });
    story.send(FileIconsMessage.RemovedFile({ id: "14" }));
    assert.deepStrictEqual(story.model.removed, ["14"]);
    story.expectNone();
  }),
);

// ---------------------------------------------------------------------------
// /settings/devices/approve
// ---------------------------------------------------------------------------

it.effect("approve device: the guide, the slots and the disabled action", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ApproveDevicePageNoDeps, {
      prefilledCode: "",
    });

    scene
      .expect(
        Locator.attr(
          "class",
          "mx-auto flex w-full max-w-lg flex-col px-6 py-16",
        ),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Add a device" }))
      .toHaveAttribute("class", "text-lg font-medium leading-none");
    scene.expect(Locator.text("Beta")).toExist();

    scene
      .expect(Locator.text("Install the gaia CLI"))
      .toHaveAttribute("class", "text-sm font-medium text-zinc-100");
    scene.expect(Locator.text("npm install -g @heygaia/cli")).toExist();
    scene.expect(Locator.text("gaia bridge add")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Copy to clipboard" }))
      .toHaveCount(2);

    scene.expect(Locator.attr("data-slot", "input-otp-slot")).toHaveCount(8);
    scene
      .expect(Locator.attr("data-active", "true"))
      .toHaveAttribute("data-slot", "input-otp-slot");
    scene
      .expect(HtmlLocator.role("button", { name: "Approve device" }))
      .toHaveAttribute("disabled");
    scene
      .expect(Locator.attr("aria-label", "Pairing code"))
      .toHaveAttribute("value", "");
  }),
);

it.effect(
  "approve device: a CLI prefill hides the guide and fills the code",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ApproveDevicePageNoDeps, {
        prefilledCode: "NS2V-YC5S",
      });

      scene.expect(Locator.text("Install the gaia CLI")).toHaveCount(0);
      scene
        .expect(
          Locator.text(
            "Confirm the code from your terminal to link this machine to your account.",
          ),
        )
        .toExist();
      scene
        .expect(Locator.attr("aria-label", "Pairing code"))
        .toHaveAttribute("value", "NS2VYC5S");
      scene
        .expect(HtmlLocator.role("button", { name: "Approve device" }))
        .toHaveAttribute("disabled", false);
    }),
);

it.effect(
  "approve device: typing normalizes the code and enables the action",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ApproveDevicePageNoDeps, {
        prefilledCode: "",
      });

      scene.type(Locator.attr("aria-label", "Pairing code"), "ns2v-yc5s");

      scene
        .expect(Locator.attr("aria-label", "Pairing code"))
        .toHaveAttribute("value", "NS2VYC5S");
      scene
        .expect(HtmlLocator.role("button", { name: "Approve device" }))
        .toHaveAttribute("disabled", false);
    }),
);

it.effect("approve device: the paired screen paints from the message", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ApproveDevicePageNoDeps, {
      prefilledCode: "NS2V-YC5S",
    });

    assert.strictEqual(story.model.code, "NS2VYC5S");
    assert.strictEqual(story.model.approvedName, null);
    story.send(ApproveDeviceMessage.Approved({ name: "Aryan's MacBook" }));
    assert.strictEqual(story.model.approvedName, "Aryan's MacBook");
    story.expectNone();
  }),
);

// ---------------------------------------------------------------------------
// /auth/link-platform
// ---------------------------------------------------------------------------

it.effect("link platform: an unknown platform paints the invalid card", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LinkPlatformPageNoDeps, {
      platformName: null,
      iconSrc: null,
      hasToken: false,
    });

    scene
      .expect(
        Locator.attr("class", "flex h-full items-center justify-center p-4"),
      )
      .toExist();
    scene
      .expect(
        Locator.text(
          "Invalid or expired link. Request a new one from your bot with /auth.",
        ),
      )
      .toExist();
    scene
      .expect(Locator.text("/auth"))
      .toHaveAttribute("class", "font-mono text-zinc-300");
    scene.expect(Locator.tag("button")).toHaveCount(0);
  }),
);

it.effect("link platform: a known platform paints the connect card", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LinkPlatformPageNoDeps, {
      platformName: "Telegram",
      iconSrc: "/images/icons/macos/telegram.webp",
      hasToken: true,
    });

    scene
      .expect(Locator.attr("src", "/images/icons/macos/telegram.webp"))
      .toHaveAttribute("alt", "Telegram icon");
    scene
      .expect(HtmlLocator.role("heading", { name: "Connect Telegram to GAIA" }))
      .toHaveAttribute("class", "mb-2 text-xl font-semibold text-white");
    scene
      .expect(
        Locator.text(
          "Chat with GAIA, your personal AI assistant, right inside Telegram. Fully synced with your account.",
        ),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Connect Telegram" }))
      .toHaveAttribute("style", /background-color:#00bbff/);
  }),
);

it.effect("link platform: a successful link swaps in the success card", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(LinkPlatformPageNoDeps, {
      platformName: "Telegram",
      iconSrc: "/images/icons/macos/telegram.webp",
      hasToken: true,
    });

    assert.isFalse(story.model.linked);
    story.send(LinkPlatformMessage.Linked());
    assert.isTrue(story.model.linked);
    story.expectNone();
  }),
);
