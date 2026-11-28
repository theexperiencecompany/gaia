import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import { WorkflowsMessage } from "../src/pages/workflows/messages";
import {
  type PublicWorkflow,
  RefreshWorkflows,
  type Workflow,
  WorkflowsPageNoDeps,
} from "../src/pages/workflows/WorkflowsPage";
import { ApiError } from "../src/services/Api";

const workflow: Workflow = {
  id: "wf_morning",
  title: "Morning briefing",
  description: "Summarize my inbox every morning.",
  steps: [{ category: "gmail" }, { category: "reminders" }],
  icon: null,
  icon_color: null,
  trigger_config: { type: "manual", trigger_name: "manual" },
  activated: true,
  total_executions: 3,
  is_system_workflow: false,
  missing_integrations: null,
  creator: null,
};

const communityWorkflow: PublicWorkflow = {
  id: "wf_community",
  title: "Weekly digest",
  description: "Send a digest every Friday.",
  slug: "weekly-digest",
  steps: [{ category: "notion" }],
  icon: null,
  icon_color: null,
  categories: ["featured"],
  trigger_config: { type: "schedule", cron_expression: "0 9 * * 5" },
  total_executions: 12,
  creator: { id: "user_1", name: "Ada", avatar: null },
};

const studyWorkflow: PublicWorkflow = {
  ...communityWorkflow,
  id: "wf_study",
  title: "Study plan",
  description: "A plan for what to study today.",
  slug: "study-plan",
  categories: ["Study"],
  creator: { id: "system", name: "GAIA Team", avatar: null },
};

const explorePage = { workflows: [], total: 0 } as const;
const emptyCommunityPage = { workflows: [], total: 0 } as const;
const communityPage = { workflows: [communityWorkflow], total: 1 };
const exploreWithFeatured = {
  workflows: [communityWorkflow, studyWorkflow],
  total: 2,
};

it.effect("a workflow card renders its title, description and state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowsPageNoDeps, {});
    scene.given(
      { category: "featured" },
      {
        workflows: [workflow],
        explore: explorePage,
        community: emptyCommunityPage,
      },
    );

    scene.expect(Locator.text("Morning briefing")).toExist();
    scene.expect(Locator.text("Summarize my inbox every morning.")).toExist();
    scene.expect(Locator.text("Activated")).toExist();
    scene.expect(Locator.text("Manual")).toExist();
    scene.expect(Locator.text("3 runs")).toExist();
  }),
);

it.effect("the empty state asks for the first workflow", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowsPageNoDeps, {});
    scene.given(
      { category: "featured" },
      {
        workflows: [],
        explore: explorePage,
        community: emptyCommunityPage,
      },
    );

    scene.expect(Locator.text("No workflows yet")).toExist();
    scene
      .expect(Locator.text("Create your first workflow to get started"))
      .toExist();
    scene.expect(Locator.text("No community workflows yet")).toExist();
  }),
);

it.effect("a community card shows its creator and run count", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowsPageNoDeps, {});
    scene.given(
      { category: "featured" },
      {
        workflows: [],
        explore: explorePage,
        community: communityPage,
      },
    );

    scene.expect(Locator.text("Weekly digest")).toExist();
    scene.expect(Locator.text("Ada")).toExist();
    scene.expect(Locator.text("12 runs")).toExist();
  }),
);

it.effect(
  "the explore section opens on featured and All shows everything",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(WorkflowsPageNoDeps, {});
      scene.given(
        { category: "featured" },
        {
          workflows: [],
          explore: exploreWithFeatured,
          community: emptyCommunityPage,
        },
      );

      scene.expect(Locator.text("Featured")).toExist();
      scene.expect(Locator.text("Study")).toExist();
      scene.expect(Locator.text("Weekly digest")).toExist();
      scene.expect(Locator.text("Study plan")).toBeAbsent();

      scene.click(Locator.text("All"));

      scene.expect(Locator.text("Study plan")).toExist();
    }),
);

it.effect("Try Again asks for a refetch", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowsPageNoDeps, {});
    scene.given(
      { category: "featured" },
      {
        explore: explorePage,
        community: emptyCommunityPage,
      },
    );
    scene.loadFailed(
      "workflows",
      new ApiError({ status: 500, message: "boom" }),
    );

    scene.expect(Locator.text("Failed to load workflows")).toExist();
    scene.click(HtmlLocator.role("button", { name: "Try Again" }));
    scene.expectExact(RefreshWorkflows);
    scene.resolve(RefreshWorkflows, Component.noop);
  }),
);

it.effect("the retry message issues RefreshWorkflows", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(WorkflowsPageNoDeps, {});
    story.given(
      { category: "featured" },
      {
        workflows: [],
        explore: explorePage,
        community: emptyCommunityPage,
      },
    );

    story.send(WorkflowsMessage.PressedTryAgain());
    story.expectExact(RefreshWorkflows);
    story.resolve(RefreshWorkflows, Component.noop);

    assert.deepStrictEqual(story.model, { category: "featured" });
  }),
);
