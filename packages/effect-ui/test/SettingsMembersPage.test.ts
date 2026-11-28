import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  CreateInvite,
  type MembersOverview,
  RevokeInvite,
  SetRegistrationPolicy,
  SettingsMembersMessage,
  SettingsMembersPageNoDeps,
} from "../src/pages/settings/SettingsMembersPage";
import { ApiError } from "../src/services/Api";

const overview: MembersOverview = {
  invites: [
    {
      created_at: "2026-11-28T10:00:00.000Z",
      expires_at: "2026-12-05T12:00:00.000Z",
      id: "inv_1",
    },
  ],
  members: [
    {
      created_at: "2026-01-01T00:00:00.000Z",
      email: "admin@gaia.local",
      name: "Ada Admin",
      role: "admin",
      user_id: "user_1",
    },
    {
      created_at: null,
      email: "grace@gaia.local",
      name: null,
      role: "member",
      user_id: "user_2",
    },
  ],
  registration_policy: "open",
};

const initialModel = { newLink: null, revokingInviteId: null };

it.effect("the overview renders the sign-up, invite and people sections", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsMembersPageNoDeps, {});
    scene.given(initialModel, { members: overview });

    scene.expect(Locator.text("Members")).toExist();
    scene
      .expect(
        Locator.text(
          "Everyone here gets their own chats, tasks and connected apps. AI provider keys are shared, and only you can change them.",
        ),
      )
      .toExist();

    scene.expect(HtmlLocator.role("region", { name: "Sign-up" })).toExist();
    scene
      .expect(HtmlLocator.role("region", { name: "Invite links" }))
      .toExist();
    scene.expect(HtmlLocator.role("region", { name: "People" })).toExist();

    scene
      .expect(HtmlLocator.role("switch", { name: "Open sign-up" }))
      .toBeChecked(true);
    scene.expect(Locator.text("Create link")).toExist();
    scene.expect(Locator.text("Unused invite link")).toExist();
    scene.expect(Locator.text("Expires December 5, 2026")).toExist();

    scene.expect(Locator.text("Ada Admin")).toExist();
    scene.expect(Locator.text("admin@gaia.local")).toExist();
    // The admin row draws a flat default Chip, not a Remove button.
    scene
      .expect(
        Locator.attr(
          "class",
          "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-default/40 text-default-700",
        ),
      )
      .toHaveCount(1);
    scene.expect(Locator.text("grace@gaia.local")).toExist();
    scene.expect(Locator.text("Remove")).toExist();
  }),
);

it.effect("the first paint is the loading skeleton", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsMembersPageNoDeps, {});
    scene.given(initialModel, {}).keepPending("members");

    scene.expect(Locator.attr("data-loaded", "false")).toHaveCount(1);
    scene.expect(Locator.text("Could not load members.")).toBeAbsent();
  }),
);

it.effect("a failed overview paints React's error line", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsMembersPageNoDeps, {});
    scene
      .given(initialModel, {})
      .loadFailed(
        "members",
        new ApiError({ status: 403, message: "Forbidden" }),
      );

    scene.expect(Locator.text("Could not load members.")).toExist();
    scene.expect(HtmlLocator.role("region", { name: "Sign-up" })).toBeAbsent();
  }),
);

it.effect("turning open sign-up off runs the policy PUT", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsMembersPageNoDeps, {});
    scene.given(initialModel, { members: overview });

    scene
      .click(HtmlLocator.role("switch", { name: "Open sign-up" }))
      .expectExact(SetRegistrationPolicy);

    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      policy: "invite_only",
    });

    // React's mutation leaves the controlled switch on the server value and
    // disables it while the PUT runs.
    const control = HtmlLocator.role("switch", { name: "Open sign-up" });
    scene.expect(control).toBeChecked(true);
    scene.expect(control).toBeDisabled();

    scene
      .resolve(
        SetRegistrationPolicy,
        SettingsMembersMessage.SavedRegistrationPolicy(),
      )
      .loaded("members", { ...overview, registration_policy: "invite_only" });

    scene
      .expect(HtmlLocator.role("switch", { name: "Open sign-up" }))
      .toBeChecked(false);
    scene
      .expect(HtmlLocator.role("switch", { name: "Open sign-up" }))
      .toBeDisabled(false);
  }),
);

it.effect("creating an invite shows the one-time link", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsMembersPageNoDeps, {});
    scene.given(initialModel, { members: overview });

    scene
      .click(HtmlLocator.role("button", { name: "Create link" }))
      .expectExact(CreateInvite);

    // The spinner adds "Loading" to the button's accessible name.
    scene
      .expect(HtmlLocator.role("button", { name: "Loading Create link" }))
      .toBeDisabled();

    scene.resolve(
      CreateInvite,
      SettingsMembersMessage.CreatedInviteLink({
        link: "https://gaia.local/signup?invite=tok_1",
      }),
    );

    scene
      .expect(HtmlLocator.role("textbox", { name: "New invite link" }))
      .toHaveValue("https://gaia.local/signup?invite=tok_1");
    scene
      .expect(HtmlLocator.role("button", { name: "Copy invite link" }))
      .toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Create link" }))
      .toBeDisabled(false);
  }),
);

it.effect(
  "revoking the pending invite removes the row and its button state",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(SettingsMembersPageNoDeps, {});
      story.loaded("members", overview);

      story.send(
        SettingsMembersMessage.PressedRevokeInvite({ inviteId: "inv_1" }),
      );

      story.expectExact(RevokeInvite);
      assert.deepStrictEqual(story.pending[0]?.command.args, {
        inviteId: "inv_1",
      });
      assert.strictEqual(story.model.revokingInviteId, "inv_1");

      story
        .resolve(RevokeInvite, SettingsMembersMessage.RevokedInvite())
        .loaded("members", { ...overview, invites: [] });

      assert.isNull(story.model.revokingInviteId);
    }),
);
